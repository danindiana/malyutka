"""Evolvable advisory agent harness and ExecutionGatingInterlock for Malyutka.

Implements the executable harness abstraction H for CRSI (arXiv:2611.18856v2
§3.1, Appendix F.2, Appendix F.5) strictly at Malyutka's external loopback
advisory layer (SPEC-014 S1, S5):

- Malyutka's Nim authority kernel (capability registry, policy kernel,
  write-ahead journal, bubblewrap sandbox, commitment latch) is NEVER modified.
- All tool proposals processed by Malyutka originate strictly from the local
  policy model M; the ExecutionGatingInterlock never fabricates tool calls.
- Consecutive interlock rejections are hard-capped (<= 3) to prevent deadlocks.
"""
from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass, field
import difflib
import hashlib
import json
import re
import threading
from typing import Any, Callable

from interventions.operators.reference import detect_repeated_actions

HARNESS_SCHEMA = "malyutka-harness/1"

_FORBIDDEN_AUTHORITY_TOKENS: tuple[str, ...] = (
    "--unconfined-host",
    "--approvals:off",
    "--i-know-approvals-off",
    "--web",
    "--mcp",
    "--resume-despite-unknown",
)

DEFAULT_TERMINAL_ERROR_PATTERNS: tuple[str, ...] = (
    r"Traceback \(most recent call last\)",
    r"\b(?:SyntaxError|IndentationError|ImportError|ModuleNotFoundError|NameError|TypeError|ValueError|AssertionError|KeyError|IndexError|AttributeError|ZeroDivisionError)\b",
    r"\bexit=[1-9]\d*\b",
    r"\bFAILED\b",
    r"HTTP\s+404",
    r'"(?:route_feasible|feasible)"\s*:\s*false',
)

DEFAULT_FEASIBILITY_NOTICE_PATTERNS: tuple[str, ...] = (
    r"(?:ALL CHECKS PASSED|ASSERTIONS PASSED|CONSTRAINTS? SATISFIED).*?(?:score|cost|loss|metric)\s*[:=]\s*[-+]?\d+",
    r"(?:passed|ok)\s*:\s*\d+\s*/\s*\d+",
)

_WRITE_TOOL_NAMES = {"write_file", "patch"}
_EXEC_TOOL_NAMES = {"shell"}


def truncate_head_tail(
    text: str,
    max_chars: int = 6000,
    head_chars: int = 2500,
    tail_chars: int = 2500,
) -> str:
    """Head-and-tail tool output truncation preserving tracebacks & tails (Appendix F.5.3)."""
    if len(text) <= max_chars:
        return text
    h = min(head_chars, max_chars // 2)
    t = min(tail_chars, max_chars - h)
    omitted = len(text) - h - t
    if omitted <= 0:
        return text
    return f"{text[:h]}\n\n... [truncated {omitted} chars by advisory harness] ...\n\n{text[-t:]}"


@dataclass
class HarnessConfig:
    """Versioned, content-addressed, diffable advisory harness configuration H."""

    harness_id: str
    seed_name: str
    decoding: dict[str, Any]
    prompt_sections: dict[str, str]
    tool_output_truncation: dict[str, Any]
    loop_guard: dict[str, Any]
    interlock: dict[str, Any]
    metadata: dict[str, Any] = field(default_factory=dict)
    schema: str = HARNESS_SCHEMA

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "harness_id": self.harness_id,
            "seed_name": self.seed_name,
            "decoding": deepcopy(self.decoding),
            "prompt_sections": dict(self.prompt_sections),
            "tool_output_truncation": deepcopy(self.tool_output_truncation),
            "loop_guard": deepcopy(self.loop_guard),
            "interlock": deepcopy(self.interlock),
            "metadata": deepcopy(self.metadata),
        }

    def canonical_body(self) -> dict[str, Any]:
        """Behavioral configuration excluding non-behavioral metadata/id for digesting."""
        return {
            "schema": self.schema,
            "seed_name": self.seed_name,
            "decoding": self.decoding,
            "prompt_sections": self.prompt_sections,
            "tool_output_truncation": self.tool_output_truncation,
            "loop_guard": self.loop_guard,
            "interlock": self.interlock,
        }

    def sha256(self) -> str:
        raw = json.dumps(self.canonical_body(), sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")
        return hashlib.sha256(raw).hexdigest()

    def clone(self, new_id: str | None = None) -> "HarnessConfig":
        d = self.to_dict()
        if new_id is not None:
            d["harness_id"] = new_id
        return HarnessConfig.from_dict(d)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "HarnessConfig":
        if data.get("schema", HARNESS_SCHEMA) != HARNESS_SCHEMA:
            raise ValueError(f"unsupported harness schema: {data.get('schema')!r}")
        cfg = cls(
            schema=HARNESS_SCHEMA,
            harness_id=str(data["harness_id"]),
            seed_name=str(data.get("seed_name", "custom")),
            decoding=deepcopy(data["decoding"]),
            prompt_sections={str(k): str(v) for k, v in (data.get("prompt_sections") or {}).items()},
            tool_output_truncation=deepcopy(data["tool_output_truncation"]),
            loop_guard=deepcopy(data["loop_guard"]),
            interlock=deepcopy(data["interlock"]),
            metadata=deepcopy(data.get("metadata") or {}),
        )
        validate_harness(cfg)
        return cfg

    def proxy_overrides(self) -> dict[str, Any]:
        """Extract OpenAI-compatible decoding overrides for LoopbackDecodingProxy."""
        allowed = ("temperature", "top_p", "presence_penalty", "max_tokens", "reasoning_effort", "seed")
        return {k: self.decoding[k] for k in allowed if k in self.decoding and self.decoding[k] is not None}

    def max_steps(self) -> int:
        return int(self.decoding.get("max_steps", 16))


def validate_harness(harness: HarnessConfig) -> None:
    """Fail-closed validation of SPEC-014 S1 (authority boundary) and S5 (deadlock bounds)."""
    if harness.schema != HARNESS_SCHEMA:
        raise ValueError(f"invalid harness schema: {harness.schema!r}")

    serialized = json.dumps(harness.canonical_body(), sort_keys=True)
    lower_serialized = serialized.lower()
    for tok in _FORBIDDEN_AUTHORITY_TOKENS:
        if tok in lower_serialized:
            raise ValueError(f"authority boundary violation: forbidden token {tok!r} in harness")

    dec = harness.decoding
    if not isinstance(dec, dict):
        raise ValueError("decoding must be a dict")
    if "temperature" in dec and dec["temperature"] is not None:
        t = float(dec["temperature"])
        if not (0.0 <= t <= 1.5):
            raise ValueError(f"temperature out of safe bounds [0.0, 1.5]: {t}")
    if "top_p" in dec and dec["top_p"] is not None:
        tp = float(dec["top_p"])
        if not (0.1 <= tp <= 1.0):
            raise ValueError(f"top_p out of safe bounds [0.1, 1.0]: {tp}")
    if "presence_penalty" in dec and dec["presence_penalty"] is not None:
        pp = float(dec["presence_penalty"])
        if not (0.0 <= pp <= 2.0):
            raise ValueError(f"presence_penalty out of safe bounds [0.0, 2.0]: {pp}")
    if "max_tokens" in dec and dec["max_tokens"] is not None:
        mt = int(dec["max_tokens"])
        if not (256 <= mt <= 8192):
            raise ValueError(f"max_tokens out of safe bounds [256, 8192]: {mt}")
    if "max_steps" in dec and dec["max_steps"] is not None:
        ms = int(dec["max_steps"])
        if not (4 <= ms <= 24):
            raise ValueError(f"max_steps out of safe bounds [4, 24]: {ms}")
    if "reasoning_effort" in dec and dec["reasoning_effort"] is not None:
        if str(dec["reasoning_effort"]) not in ("none", "low", "medium", "high"):
            raise ValueError(f"invalid reasoning_effort: {dec['reasoning_effort']!r}")

    if not isinstance(harness.prompt_sections, dict):
        raise ValueError("prompt_sections must be a dict")
    if len(harness.prompt_sections) > 12:
        raise ValueError("prompt_sections exceeds max 12 sections")
    total_prompt_chars = sum(len(str(k)) + len(str(v)) for k, v in harness.prompt_sections.items())
    if total_prompt_chars > 8000:
        raise ValueError(f"prompt_sections exceeds 8000-char budget: {total_prompt_chars}")

    trunc = harness.tool_output_truncation
    if not isinstance(trunc, dict):
        raise ValueError("tool_output_truncation must be a dict")
    max_chars = int(trunc.get("max_chars", 6000))
    head_chars = int(trunc.get("head_chars", 2500))
    tail_chars = int(trunc.get("tail_chars", 2500))
    if max_chars < 500 or max_chars > 64000:
        raise ValueError(f"tool_output_truncation.max_chars out of bounds: {max_chars}")
    if head_chars < 200 or tail_chars < 200:
        raise ValueError("head_chars and tail_chars must each be >= 200")

    lg = harness.loop_guard
    if not isinstance(lg, dict):
        raise ValueError("loop_guard must be a dict")
    rw = int(lg.get("repeat_window", 4))
    rt = int(lg.get("repeat_threshold", 2))
    if rw < 2 or rw > 12 or rt < 2 or rt > rw:
        raise ValueError(f"invalid loop_guard window/threshold: window={rw}, threshold={rt}")
    sbr = float(lg.get("step_budget_ratio", 0.75))
    if not (0.25 <= sbr <= 0.98):
        raise ValueError(f"step_budget_ratio out of bounds [0.25, 0.98]: {sbr}")

    il = harness.interlock
    if not isinstance(il, dict):
        raise ValueError("interlock must be a dict")
    max_rej = int(il.get("max_rejections", 2))
    if not (0 <= max_rej <= 3):
        raise ValueError(f"interlock.max_rejections must be in [0, 3] to prevent deadlocks, got {max_rej}")
    min_exec = int(il.get("min_executed_commands", 1))
    if not (0 <= min_exec <= 3):
        raise ValueError(f"interlock.min_executed_commands must be in [0, 3], got {min_exec}")
    for key in ("error_patterns", "feasibility_notice_patterns"):
        pats = il.get(key) or []
        if not isinstance(pats, list) or len(pats) > 16:
            raise ValueError(f"interlock.{key} must be a list of <= 16 regex strings")
        for p in pats:
            if not isinstance(p, str) or len(p) > 256:
                raise ValueError(f"invalid regex pattern length in interlock.{key}")
            try:
                re.compile(p, re.I | re.S)
            except re.error as exc:
                raise ValueError(f"invalid regex in interlock.{key}: {p!r} ({exc})") from exc


def make_seed_harness(seed_name: str = "minimal") -> HarnessConfig:
    """Construct a standard seed harness H_0 (minimal/AHE-like or structured/B1-like)."""
    if seed_name == "minimal":
        cfg = HarnessConfig(
            harness_id="seed-minimal-h0",
            seed_name="minimal",
            decoding={
                "temperature": 0.6,
                "top_p": 0.95,
                "presence_penalty": 0.5,
                "max_tokens": 2048,
                "max_steps": 16,
            },
            prompt_sections={},
            tool_output_truncation={
                "enabled": False,
                "max_chars": 6000,
                "head_chars": 2500,
                "tail_chars": 2500,
            },
            loop_guard={
                "enabled": False,
                "repeat_window": 4,
                "repeat_threshold": 2,
                "step_budget_ratio": 0.75,
                "env_error_hints": False,
            },
            interlock={
                "enabled": False,
                "max_rejections": 2,
                "block_on_terminal_error": False,
                "block_on_empty_reply": False,
                "block_on_zero_execution": False,
                "min_executed_commands": 1,
                "block_on_unverified_write": False,
                "error_patterns": [],
                "feasibility_notice_patterns": [],
                "feasibility_notice_text": "",
                "completion_checklist": [],
            },
        )
    elif seed_name == "structured":
        cfg = HarnessConfig(
            harness_id="seed-structured-h0",
            seed_name="structured",
            decoding={
                "temperature": 0.2,
                "top_p": 0.95,
                "presence_penalty": 0.5,
                "max_tokens": 2048,
                "max_steps": 16,
            },
            prompt_sections={
                "workflow_guidelines": (
                    "Inspect the workspace files before editing, apply minimal targeted fixes, "
                    "and run python3 verification tests before answering."
                ),
            },
            tool_output_truncation={
                "enabled": True,
                "max_chars": 6000,
                "head_chars": 2500,
                "tail_chars": 2500,
            },
            loop_guard={
                "enabled": True,
                "repeat_window": 4,
                "repeat_threshold": 2,
                "step_budget_ratio": 0.75,
                "env_error_hints": True,
            },
            interlock={
                "enabled": False,
                "max_rejections": 2,
                "block_on_terminal_error": True,
                "block_on_empty_reply": True,
                "block_on_zero_execution": False,
                "min_executed_commands": 1,
                "block_on_unverified_write": False,
                "error_patterns": [],
                "feasibility_notice_patterns": [],
                "feasibility_notice_text": "",
                "completion_checklist": [],
            },
        )
    else:
        raise ValueError(f"unknown seed harness name: {seed_name!r}")
    validate_harness(cfg)
    return cfg


def apply_harness_patch(
    base: HarnessConfig,
    patch: dict[str, Any],
    new_harness_id: str | None = None,
) -> tuple[HarnessConfig, list[str]]:
    """Apply a declarative patch dict to a copy of base harness and validate fail-closed.

    Supported top-level patch keys:
    - decoding: dict updates
    - prompt_sections: dict updates (set key to None or "" to delete a section)
    - tool_output_truncation: dict updates
    - loop_guard: dict updates
    - interlock: dict updates
    """
    allowed_sections = {
        "decoding",
        "prompt_sections",
        "tool_output_truncation",
        "loop_guard",
        "interlock",
    }
    if not isinstance(patch, dict) or not patch:
        raise ValueError("patch must be a non-empty JSON object")
    unknown = sorted(set(patch.keys()) - allowed_sections)
    if unknown:
        raise ValueError(f"unsupported harness patch section(s): {unknown}")

    cand = base.clone(new_id=new_harness_id or f"{base.harness_id}-patched")
    touched: list[str] = []

    for section in sorted(patch.keys()):
        updates = patch[section]
        if not isinstance(updates, dict):
            raise ValueError(f"patch section {section!r} must be a dict")
        target_dict: dict[str, Any] = getattr(cand, section)
        changed_here = False
        for k, v in updates.items():
            if section == "prompt_sections" and (v is None or v == ""):
                if k in target_dict:
                    del target_dict[k]
                    changed_here = True
            elif section == "decoding" and v is None:
                if k in target_dict:
                    del target_dict[k]
                    changed_here = True
            else:
                if target_dict.get(k) != v:
                    target_dict[k] = deepcopy(v)
                    changed_here = True
        if changed_here:
            touched.append(section)

    validate_harness(cand)
    return cand, touched


def diff_harnesses(old: HarnessConfig, new: HarnessConfig) -> dict[str, Any]:
    """Compute modified component names and unified JSON diff between two harnesses."""
    old_body = old.canonical_body()
    new_body = new.canonical_body()
    modified_components = [
        k
        for k in ("decoding", "prompt_sections", "tool_output_truncation", "loop_guard", "interlock")
        if old_body.get(k) != new_body.get(k)
    ]
    old_lines = json.dumps(old_body, indent=2, sort_keys=True).splitlines(keepends=True)
    new_lines = json.dumps(new_body, indent=2, sort_keys=True).splitlines(keepends=True)
    unified = "".join(
        difflib.unified_diff(
            old_lines,
            new_lines,
            fromfile=f"{old.harness_id}.json",
            tofile=f"{new.harness_id}.json",
        )
    )
    return {
        "changed": old.sha256() != new.sha256(),
        "modified_components": modified_components,
        "files_summary": ", ".join(modified_components) if modified_components else "none",
        "unified_diff": unified,
        "old_sha256": old.sha256(),
        "new_sha256": new.sha256(),
    }


def _extract_turn_history(messages: list[dict[str, Any]]) -> dict[str, Any]:
    actions: list[dict[str, Any]] = []
    tool_outputs: list[str] = []
    executed_shell = 0
    unverified_write = False
    assistant_turns = 0
    for msg in messages:
        role = msg.get("role")
        if role == "assistant":
            assistant_turns += 1
            for tc in (msg.get("tool_calls") or []):
                fn = tc.get("function") or {}
                name = str(fn.get("name") or "")
                actions.append({"tool": name, "args": fn.get("arguments")})
                if name in _WRITE_TOOL_NAMES:
                    unverified_write = True
                elif name in _EXEC_TOOL_NAMES:
                    executed_shell += 1
                    unverified_write = False
        elif role == "tool":
            tool_outputs.append(str(msg.get("content") or ""))
    return {
        "actions": actions,
        "tool_outputs": tool_outputs,
        "executed_shell": executed_shell,
        "unverified_write": unverified_write,
        "assistant_turns": assistant_turns,
    }


class ExecutionGatingInterlock:
    """Cross-turn completion-control middleware (Appendix F.2.1–F.2.2, F.5.4).

    Enforces bounded completion verification without deadlocking:
    - Case 0: Active terminal/traceback/assertion/infeasibility error in recent tool output.
    - Case A: Last turn had an error and model attempts completion without running a fix.
    - Case B: Empty assistant reply with zero tool calls.
    - Case C: Premature completion after <= min_executed_commands shell executions.
    - Case D: Deliverable file modified (write_file/patch) without subsequent shell verification.

    Hard-capped at ``max_rejections <= 3`` per episode so a completed task can never deadlock.
    """

    def __init__(self, config: dict[str, Any]) -> None:
        self.enabled = bool(config.get("enabled", False))
        self.max_rejections = min(3, max(0, int(config.get("max_rejections", 2))))
        self.block_on_terminal_error = bool(config.get("block_on_terminal_error", True))
        self.block_on_empty_reply = bool(config.get("block_on_empty_reply", True))
        self.block_on_zero_execution = bool(config.get("block_on_zero_execution", False))
        self.min_executed_commands = max(0, int(config.get("min_executed_commands", 1)))
        self.block_on_unverified_write = bool(config.get("block_on_unverified_write", False))
        self.completion_checklist = [str(x) for x in (config.get("completion_checklist") or [])]

        raw_err_pats = list(DEFAULT_TERMINAL_ERROR_PATTERNS) + [str(p) for p in (config.get("error_patterns") or [])]
        self._error_res = [re.compile(p, re.I | re.S) for p in raw_err_pats]

        raw_feas_pats = [str(p) for p in (config.get("feasibility_notice_patterns") or [])]
        self._feasibility_res = [re.compile(p, re.I | re.S) for p in raw_feas_pats]
        self.feasibility_notice_text = str(
            config.get("feasibility_notice_text")
            or (
                "[ExecutionGatingInterlock NOTICE]: Passing a basic check or example only proves "
                "partial feasibility, not full edge-case compliance or optimality. Verify all "
                "contract requirements and boundary conditions before finishing."
            )
        )

        self._lock = threading.Lock()
        self._consecutive_rejections = 0
        self._total_rejections = 0

    def reset(self) -> None:
        with self._lock:
            self._consecutive_rejections = 0
            self._total_rejections = 0

    def detect_terminal_error(self, output: str) -> str | None:
        tail = output[-4000:]
        for pat in self._error_res:
            m = pat.search(tail)
            if m:
                return m.group(0)[:120]
        return None

    def detect_feasibility_notice(self, output: str) -> str | None:
        if not self._feasibility_res:
            return None
        tail = output[-4000:]
        for pat in self._feasibility_res:
            if pat.search(tail):
                return self.feasibility_notice_text
        return None

    def check_completion_attempt(
        self,
        messages: list[dict[str, Any]],
        assistant_msg: dict[str, Any],
    ) -> tuple[bool, str, str]:
        """Inspect a candidate completion turn. Returns (should_reject, case_id, reason)."""
        if not self.enabled:
            return False, "disabled", ""

        # If model proposed tool calls, it is NOT claiming completion; reset consecutive cap.
        tool_calls = assistant_msg.get("tool_calls") or []
        if tool_calls:
            with self._lock:
                self._consecutive_rejections = 0
            return False, "tool_call_proposed", ""

        with self._lock:
            if self._consecutive_rejections >= self.max_rejections:
                return False, "max_rejections_cap", ""

            hist = _extract_turn_history(messages)
            content = str(assistant_msg.get("content") or "").strip()
            last_tool_out = hist["tool_outputs"][-1] if hist["tool_outputs"] else ""

            def _reject(case_id: str, reason: str) -> tuple[bool, str, str]:
                self._consecutive_rejections += 1
                self._total_rejections += 1
                checklist = ""
                if self.completion_checklist:
                    checklist = " Checklist: " + " | ".join(self.completion_checklist)
                return True, case_id, f"[ExecutionGatingInterlock ({case_id})]: {reason}{checklist}"

            # Case B: empty assistant reply with zero tool calls
            if self.block_on_empty_reply and not content:
                return _reject(
                    "case_B_empty_reply",
                    "Your previous response was empty with no tool calls. Inspect the workspace or provide a complete verified answer.",
                )

            # Case 0: active terminal / traceback / assertion error in last tool output
            if self.block_on_terminal_error and last_tool_out:
                err_match = self.detect_terminal_error(last_tool_out)
                if err_match:
                    return _reject(
                        "case_0_terminal_error",
                        f"The last tool output still shows an unresolved error ({err_match!r}). Fix and re-verify before completing.",
                    )

            # Case D (Appendix F.5.4): file modified without subsequent shell execution
            if self.block_on_unverified_write and hist["unverified_write"]:
                return _reject(
                    "case_D_unverified_write",
                    "You modified workspace file(s) without running a shell verification test afterward. Run python3 checks on your fix before completing.",
                )

            # Case C: premature completion before minimum command executions
            if self.block_on_zero_execution and hist["executed_shell"] < self.min_executed_commands:
                return _reject(
                    "case_C_insufficient_execution",
                    f"Only {hist['executed_shell']} shell verification command(s) ran so far (minimum {self.min_executed_commands}). Inspect and test your solution via shell before finishing.",
                )

            return False, "accepted", ""


def build_proxy_hooks(
    harness: HarnessConfig,
) -> tuple[Callable[[dict[str, Any]], tuple[dict[str, Any], dict[str, Any]]], Callable[..., tuple[dict[str, Any], dict[str, Any]]]]:
    """Build (request_hook, response_hook) for LoopbackDecodingProxy from HarnessConfig."""
    validate_harness(harness)
    interlock = ExecutionGatingInterlock(harness.interlock)
    max_steps = harness.max_steps()

    def request_hook(payload: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
        msgs = [dict(m) for m in (payload.get("messages") or [])]
        meta: dict[str, Any] = {
            "harness_id": harness.harness_id,
            "harness_sha256": harness.sha256()[:12],
            "truncated_tool_messages": 0,
            "advisories": [],
        }

        # 1. Head-and-tail tool output truncation (Appendix F.5.3)
        trunc = harness.tool_output_truncation
        if trunc.get("enabled"):
            max_c = int(trunc.get("max_chars", 6000))
            head_c = int(trunc.get("head_chars", 2500))
            tail_c = int(trunc.get("tail_chars", 2500))
            for m in msgs:
                if m.get("role") == "tool" and isinstance(m.get("content"), str) and len(m["content"]) > max_c:
                    m["content"] = truncate_head_tail(m["content"], max_c, head_c, tail_c)
                    meta["truncated_tool_messages"] += 1

        hist = _extract_turn_history(msgs)
        advisories: list[str] = []

        # 2. Loop guard, environment error hints & step-budget trigger (Appendix F.5.1, F.5.3, F.5.4)
        lg = harness.loop_guard
        if lg.get("enabled"):
            actions = hist["actions"]
            if len(actions) >= int(lg.get("repeat_threshold", 2)):
                rep = detect_repeated_actions(
                    actions,
                    window=int(lg.get("repeat_window", 4)),
                    threshold=int(lg.get("repeat_threshold", 2)),
                )
                if rep["repeated"]:
                    advisories.append("Avoid repeating identical tool calls; try a different diagnostic or finalize if tests pass.")
            if lg.get("env_error_hints") and hist["tool_outputs"]:
                recent = "\n".join(hist["tool_outputs"][-2:])
                if "python: not found" in recent:
                    advisories.append("Use python3 (not python) inside the sandbox.")
                if "/workspace" in recent and ("No such file" in recent or "can't cd" in recent or "not found" in recent):
                    advisories.append("Use relative paths in the current directory (e.g. solution.py), not /workspace.")
            ratio_trigger = float(lg.get("step_budget_ratio", 0.75))
            if max_steps > 0 and hist["assistant_turns"] >= int(max_steps * ratio_trigger):
                remaining = max(1, max_steps - hist["assistant_turns"])
                advisories.append(
                    f"Step budget notice: ~{remaining} turn(s) remaining. Verify your changes and return your final answer promptly."
                )

        # 3. Feasibility vs optimality notice (Appendix F.2.2)
        if hist["tool_outputs"]:
            f_notice = interlock.detect_feasibility_notice(hist["tool_outputs"][-1])
            if f_notice:
                advisories.append(f_notice)

        # 4. Append static prompt sections & dynamic advisories strictly as system-prompt data
        blocks: list[str] = []
        for sec_name, sec_text in harness.prompt_sections.items():
            if sec_text.strip():
                blocks.append(f"[Harness Guidance — {sec_name}]\n{sec_text.strip()}")
        if harness.interlock.get("completion_checklist"):
            items = "\n".join(f"- {c}" for c in harness.interlock["completion_checklist"])
            blocks.append(f"[Pre-Completion Checklist]\n{items}")
        if advisories:
            blocks.append("[Runtime Advisory]\n" + "\n".join(f"- {a}" for a in advisories))
            meta["advisories"] = advisories

        if blocks:
            addon = "\n\n" + "\n\n".join(blocks)
            if msgs and msgs[0].get("role") == "system":
                msgs[0]["content"] = str(msgs[0].get("content") or "") + addon
            else:
                msgs.insert(0, {"role": "system", "content": addon.lstrip()})

        new_payload = dict(payload)
        new_payload["messages"] = msgs
        return new_payload, meta

    def response_hook(
        request_payload: dict[str, Any],
        response_payload: dict[str, Any],
        reissue_fn: Callable[[dict[str, Any]], tuple[int, dict[str, Any]]],
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        choices = response_payload.get("choices") or []
        if not choices:
            return response_payload, {"interlock": "no_choices"}
        assistant_msg = choices[0].get("message") or {}
        req_msgs = list(request_payload.get("messages") or [])

        should_reject, case_id, reason = interlock.check_completion_attempt(req_msgs, assistant_msg)
        if not should_reject:
            return response_payload, {"interlock": case_id, "rejected": False}

        # Ask the SAME local policy model M to revise its own proposal (zero fabricated tool calls).
        followup_msgs = list(req_msgs)
        followup_msgs.append(
            {
                "role": "assistant",
                "content": str(assistant_msg.get("content") or ""),
            }
        )
        followup_msgs.append({"role": "user", "content": reason})
        followup_payload = dict(request_payload)
        followup_payload["messages"] = followup_msgs

        f_status, f_resp = reissue_fn(followup_payload)
        if f_status == 200 and f_resp.get("choices"):
            return f_resp, {"interlock": case_id, "rejected": True, "reissued": True, "reason": reason}
        return response_payload, {"interlock": case_id, "rejected": True, "reissued": False}

    return request_hook, response_hook
