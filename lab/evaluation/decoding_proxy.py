"""Loopback-only M2/M3 decoding-control and token-telemetry proxy for local Ollama.

Preserves MALA-01 v0.1.0 and Malyutka's Nim authority kernel untouched while:
1. Enforcing pinned OpenAI-compatible decoding overrides (e.g. temperature,
   top_p, presence_penalty, reasoning_effort, max_tokens, seed) on
   /v1/chat/completions.
2. Recording exact server-reported prompt_tokens, completion_tokens (including
   reasoning tokens), cached_tokens, finish_reason, and per-call wall latency
   to an append-only JSONL telemetry file outside the workspace.
3. Failing closed if the upstream URL is not local loopback.
"""
from __future__ import annotations

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import pathlib
import threading
import time
from typing import Any
from urllib.parse import urlparse
import urllib.error
import urllib.request


_LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1"}


def _assert_loopback(url: str) -> None:
    parsed = urlparse(url)
    if parsed.scheme != "http" or parsed.hostname not in _LOOPBACK_HOSTS:
        raise ValueError(f"upstream URL must be local http loopback, got {url!r}")


class LoopbackDecodingProxy:
    """Thread-safe local loopback proxy injecting decoding overrides & logging usage."""

    def __init__(
        self,
        upstream_base_url: str,
        overrides: dict[str, Any],
        telemetry_path: pathlib.Path,
        timeout_sec: float = 300.0,
        request_hook: Any = None,
    ) -> None:
        _assert_loopback(upstream_base_url)
        self.upstream_base_url = upstream_base_url.rstrip("/")
        self.overrides = dict(overrides)
        self.telemetry_path = pathlib.Path(telemetry_path)
        self.telemetry_path.parent.mkdir(parents=True, exist_ok=True)
        self.timeout_sec = float(timeout_sec)
        self.request_hook = request_hook
        self._lock = threading.Lock()
        self._server: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None
        self.port: int = 0

    def _log_telemetry(self, record: dict[str, Any]) -> None:
        line = json.dumps(record, sort_keys=True) + "\n"
        with self._lock:
            with self.telemetry_path.open("a", encoding="utf-8") as fh:
                fh.write(line)

    def start(self) -> str:
        proxy = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
                return

            def _forward(self, method: str) -> None:
                length = int(self.headers.get("Content-Length", "0") or "0")
                raw_body = self.rfile.read(length) if length > 0 else b""
                target_url = f"{proxy.upstream_base_url}{self.path}"
                is_chat = method == "POST" and self.path.rstrip("/").endswith("/v1/chat/completions")

                send_body = raw_body
                req_meta: dict[str, Any] = {}
                hook_meta: dict[str, Any] = {}
                if is_chat and raw_body:
                    payload = json.loads(raw_body.decode("utf-8"))
                    for k, v in proxy.overrides.items():
                        if v is not None:
                            payload[k] = v
                    if proxy.request_hook is not None:
                        payload, hook_meta = proxy.request_hook(payload)
                    req_meta = {
                        "model": payload.get("model"),
                        "n_messages": len(payload.get("messages") or []),
                        "n_tools": len(payload.get("tools") or []),
                        "overrides": proxy.overrides,
                        "hook": hook_meta,
                    }
                    send_body = json.dumps(payload).encode("utf-8")

                headers = {"Content-Type": self.headers.get("Content-Type", "application/json")}
                req = urllib.request.Request(
                    target_url,
                    data=send_body if method == "POST" else None,
                    headers=headers,
                    method=method,
                )
                t0 = time.monotonic()
                try:
                    with urllib.request.urlopen(req, timeout=proxy.timeout_sec) as resp:
                        resp_bytes = resp.read()
                        status = resp.status
                        content_type = resp.headers.get("Content-Type", "application/json")
                except urllib.error.HTTPError as err:
                    resp_bytes = err.read()
                    status = err.code
                    content_type = err.headers.get("Content-Type", "application/json")
                elapsed = time.monotonic() - t0

                if is_chat:
                    usage: dict[str, Any] = {}
                    finish_reason = None
                    content_chars = 0
                    reasoning_chars = 0
                    tool_call_count = 0
                    if status == 200:
                        try:
                            parsed = json.loads(resp_bytes.decode("utf-8"))
                            usage = parsed.get("usage") or {}
                            choices = parsed.get("choices") or []
                            if choices:
                                c0 = choices[0]
                                finish_reason = c0.get("finish_reason")
                                msg = c0.get("message") or {}
                                content_chars = len(msg.get("content") or "")
                                reasoning_chars = len(msg.get("reasoning") or "")
                                tool_call_count = len(msg.get("tool_calls") or [])
                        except Exception:
                            pass
                    proxy._log_telemetry({
                        "ts": time.time(),
                        "path": self.path,
                        "status": status,
                        "elapsed_seconds": round(elapsed, 6),
                        "request": req_meta,
                        "usage": usage,
                        "finish_reason": finish_reason,
                        "content_chars": content_chars,
                        "reasoning_chars": reasoning_chars,
                        "tool_call_count": tool_call_count,
                    })

                try:
                    self.send_response(status)
                    self.send_header("Content-Type", content_type)
                    self.send_header("Content-Length", str(len(resp_bytes)))
                    self.send_header("Connection", "close")
                    self.end_headers()
                    self.wfile.write(resp_bytes)
                except (BrokenPipeError, ConnectionResetError):
                    pass

            def do_GET(self) -> None:  # noqa: N802
                self._forward("GET")

            def do_POST(self) -> None:  # noqa: N802
                self._forward("POST")

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = int(self._server.server_address[1])
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        self._thread.start()
        return f"http://127.0.0.1:{self.port}"

    def stop(self) -> None:
        if self._server is not None:
            self._server.shutdown()
            self._server.server_close()
            self._server = None
        if self._thread is not None:
            self._thread.join(timeout=5.0)
            self._thread = None

    def __enter__(self) -> str:
        return self.start()

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.stop()


def summarize_telemetry_jsonl(path: pathlib.Path) -> dict[str, Any]:
    """Aggregate exact server-reported token usage and latency from a proxy log."""
    calls = 0
    http_errors = 0
    prompt_tokens = 0
    completion_tokens = 0
    cached_tokens = 0
    total_tokens = 0
    total_elapsed = 0.0
    reasoning_chars = 0
    content_chars = 0
    tool_calls = 0
    if not path.exists():
        return {"calls": 0}
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        rec = json.loads(line)
        calls += 1
        if rec.get("status") != 200:
            http_errors += 1
        usage = rec.get("usage") or {}
        prompt_tokens += int(usage.get("prompt_tokens") or 0)
        completion_tokens += int(usage.get("completion_tokens") or 0)
        total_tokens += int(usage.get("total_tokens") or 0)
        ptd = usage.get("prompt_tokens_details") or {}
        cached_tokens += int(ptd.get("cached_tokens") or 0)
        total_elapsed += float(rec.get("elapsed_seconds") or 0.0)
        reasoning_chars += int(rec.get("reasoning_chars") or 0)
        content_chars += int(rec.get("content_chars") or 0)
        tool_calls += int(rec.get("tool_call_count") or 0)
    return {
        "calls": calls,
        "http_errors": http_errors,
        "prompt_tokens": prompt_tokens,
        "completion_tokens": completion_tokens,
        "cached_tokens": cached_tokens,
        "total_tokens": total_tokens,
        "total_elapsed_seconds": round(total_elapsed, 4),
        "reasoning_chars": reasoning_chars,
        "content_chars": content_chars,
        "tool_calls": tool_calls,
    }
