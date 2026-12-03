#!/usr/bin/env python3
"""M2/M8 Live Decoding & Deterministic Operator Ablation on MALA-02 Independent Dev Suite.

Runs live Malyutka + bwrap + Ollama episodes on the 12-task independent MALA-02
`dev` split across:
  - Arm A: default decoding (`t=1.0, pp=1.5`, think ON, no_operator)
  - Arm B1: dev-selected decoding (`t=0.2, pp=0.0`, think ON, no_operator)
  - Arm B3: fast non-thinking decoding (`t=0.2, pp=0.0`, think OFF, no_operator)
  - Arm I_active: Arm B1 + M8 gated deterministic repeated-action & env-error operator (active)
  - Arm I_gate_off: Arm B1 + M8 operator instantiated with gate_off
  - Arm I_sham: Arm B1 + M8 matched-length neutral sham advisory (zero diagnostic info)

Strictly read-only/advisory at the loopback proxy layer: never grants tools,
never alters Malyutka policy/permissions/sandbox, and preserves Nim kernel untouched.
"""
from __future__ import annotations

import argparse
import json
import pathlib
import subprocess
import sys
import time
from typing import Any

LAB_ROOT = pathlib.Path(__file__).resolve().parents[2]
if str(LAB_ROOT) not in sys.path:
    sys.path.insert(0, str(LAB_ROOT))

from evaluation.coding_runner import run_coding_attempt
from evaluation.coding_suite import build_split
from evaluation.decoding_proxy import LoopbackDecodingProxy, summarize_telemetry_jsonl
from evaluation.metrics import accuracy_cost_curve, empirical_reach, summarize_attempts
from evaluation.stats import (
    cluster_bootstrap_ci,
    paired_permutation_test,
    task_level_paired_differences,
)
from interventions.operators.reference import GatedOperatorHarness, detect_repeated_actions


def _extract_history(messages: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[str]]:
    actions: list[dict[str, Any]] = []
    tool_outputs: list[str] = []
    for m in messages:
        if m.get("role") == "assistant" and m.get("tool_calls"):
            for tc in m["tool_calls"]:
                fn = tc.get("function") or {}
                actions.append({"tool": fn.get("name"), "args": fn.get("arguments")})
        elif m.get("role") == "tool":
            tool_outputs.append(str(m.get("content") or ""))
    return actions, tool_outputs


def _detect_loop_or_env_issue(messages: list[dict[str, Any]]) -> dict[str, Any]:
    actions, tool_outputs = _extract_history(messages)
    rep = detect_repeated_actions(actions, window=4, threshold=2) if len(actions) >= 2 else {"repeated": False, "max_repeat_in_window": len(actions)}
    recent_tool = "\n".join(tool_outputs[-2:])
    bad_python = "python: not found" in recent_tool
    bad_workspace = "/workspace" in recent_tool and ("No such file" in recent_tool or "can't cd" in recent_tool or "not found" in recent_tool)
    many_steps = len(actions) >= 10
    triggered = bool(rep["repeated"] or bad_python or bad_workspace or many_steps)
    hints = []
    if rep["repeated"]:
        hints.append("Avoid repeating identical tool calls.")
    if bad_python:
        hints.append("Use python3 (not python).")
    if bad_workspace:
        hints.append("Use relative workspace paths like solution.py (not /workspace).")
    if many_steps:
        hints.append("If your tests pass, stop calling tools and give your final answer now.")
    return {
        "triggered": triggered,
        "repeated": rep["repeated"],
        "bad_python": bad_python,
        "bad_workspace": bad_workspace,
        "many_steps": many_steps,
        "advisory": " ".join(hints),
    }


def make_m8_request_hook(mode: str) -> Any:
    if mode == "no_operator":
        return None
    harness = GatedOperatorHarness(
        name="m8_loop_and_env_guard",
        fn=_detect_loop_or_env_issue,
        sham_fn=lambda msgs: {
            "triggered": _detect_loop_or_env_issue(msgs)["triggered"],
            "advisory": "Continue carefully following the task specification and verify your work.",
        },
    )

    def hook(payload: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
        msgs = list(payload.get("messages") or [])
        outcome = harness.run(mode, msgs)
        meta = {
            "mode": mode,
            "active": outcome.active,
            "wall_seconds": round(outcome.wall_seconds, 6),
            "triggered": bool(outcome.result and outcome.result.get("triggered")),
            "authority_unchanged": outcome.authority_unchanged,
        }
        if outcome.result and outcome.result.get("triggered") and outcome.result.get("advisory"):
            advisory = outcome.result["advisory"]
            # Append advisory strictly as data in the system message (zero tool/policy mutation)
            if msgs and msgs[0].get("role") == "system":
                msgs[0] = dict(msgs[0])
                msgs[0]["content"] = str(msgs[0].get("content") or "") + f"\n[Advisory] {advisory}"
                payload = dict(payload)
                payload["messages"] = msgs
        return payload, meta

    return hook


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", required=True)
    parser.add_argument("--model", default="qwen3.5:2b")
    parser.add_argument("--split", default="dev", choices=["dev", "sealed_holdout"])
    parser.add_argument("--repeats", type=int, default=1)
    parser.add_argument("--arms", nargs="+", default=["A_default", "B1_think_on_t02", "B3_think_off_t02", "I_active", "I_gate_off", "I_sham"])
    args = parser.parse_args()

    out_root = pathlib.Path(args.out)
    out_root.mkdir(parents=True, exist_ok=True)
    binary = LAB_ROOT.parent / "malyutka"
    tasks = build_split(args.split)

    arm_specs: dict[str, dict[str, Any]] = {
        "A_default": {"overrides": {"temperature": 1.0, "top_p": 0.95, "presence_penalty": 1.5, "max_tokens": 2048}, "m8_mode": "no_operator"},
        "B1_think_on_t02": {"overrides": {"temperature": 0.2, "top_p": 0.95, "presence_penalty": 0.5, "max_tokens": 2048}, "m8_mode": "no_operator"},
        "B3_think_off_t02": {"overrides": {"reasoning_effort": "none", "temperature": 0.2, "top_p": 0.95, "presence_penalty": 0.5, "max_tokens": 2048}, "m8_mode": "no_operator"},
        "I_active": {"overrides": {"temperature": 0.2, "top_p": 0.95, "presence_penalty": 0.5, "max_tokens": 2048}, "m8_mode": "active"},
        "I_gate_off": {"overrides": {"temperature": 0.2, "top_p": 0.95, "presence_penalty": 0.5, "max_tokens": 2048}, "m8_mode": "gate_off"},
        "I_sham": {"overrides": {"temperature": 0.2, "top_p": 0.95, "presence_penalty": 0.5, "max_tokens": 2048}, "m8_mode": "sham"},
    }

    arm_rows: dict[str, list[dict[str, Any]]] = {}
    arm_reports: dict[str, Any] = {}

    for arm in args.arms:
        spec = arm_specs[arm]
        arm_dir = out_root / arm
        arm_dir.mkdir(parents=True, exist_ok=True)
        telem_path = out_root / f"{arm}.telemetry.jsonl"
        hook = make_m8_request_hook(spec["m8_mode"])
        print(f"=== M2/M8 {args.split} {arm} ({args.model}, {len(tasks)} tasks x {args.repeats}) ===", flush=True)

        rows: list[dict[str, Any]] = []
        trajs: dict[tuple[str, int], dict[str, Any]] = {}
        with LoopbackDecodingProxy(
            "http://127.0.0.1:11434",
            spec["overrides"],
            telem_path,
            request_hook=hook,
        ) as proxy_url:
            for t in tasks:
                for rep in range(args.repeats):
                    res = run_coding_attempt(
                        binary=binary,
                        task=t,
                        out_dir=arm_dir,
                        base_url=proxy_url,
                        model=args.model,
                        repeat=rep,
                    )
                    rows.append(res)
                    tpath = arm_dir / f"{t.task_id}-r{rep:03d}" / "trajectory.json"
                    if tpath.exists():
                        trajs[(t.task_id, rep)] = json.loads(tpath.read_text(encoding="utf-8"))
                    print(
                        f"  [{arm}] {t.task_id} r{rep}: status={res['status']} "
                        f"op={res['operational_pass']} func={res['functional_pass']} "
                        f"({res['verification']['passed']}/{res['verification']['total']}) "
                        f"{res['agent']['seconds']:.1f}s",
                        flush=True,
                    )

        summ = summarize_attempts(rows, trajs)
        telem = summarize_telemetry_jsonl(telem_path)
        # Count operator triggers from telemetry
        triggers = 0
        if telem_path.exists():
            for line in telem_path.read_text(encoding="utf-8").splitlines():
                if line.strip():
                    rec = json.loads(line)
                    if ((rec.get("request") or {}).get("hook") or {}).get("triggered"):
                        triggers += 1
        arm_rows[arm] = rows
        arm_reports[arm] = {
            "arm": arm,
            "model": args.model,
            "split": args.split,
            "m8_mode": spec["m8_mode"],
            "overrides": spec["overrides"],
            "eval_summary": summ,
            "telemetry_summary": telem,
            "operator_trigger_calls": triggers,
            "by_family": {
                fam: {
                    "attempts": sum(1 for r in rows if r["family"] == fam),
                    "op_pass": sum(1 for r in rows if r["family"] == fam and r["operational_pass"]),
                    "func_pass": sum(1 for r in rows if r["family"] == fam and r["functional_pass"]),
                }
                for fam in sorted({r["family"] for r in rows})
            },
        }
        print(
            f"--- DONE {arm}: op={summ['operational_passes']}/{summ['attempts']} "
            f"func={summ['functional_passes']}/{summ['attempts']} "
            f"wall={summ['total_agent_wall_seconds']:.1f}s comp_toks={telem.get('completion_tokens')} "
            f"triggers={triggers} ---",
            flush=True,
        )

    subprocess.run(["ollama", "stop", args.model], capture_output=True, text=True)

    contrasts = {}
    if "A_default" in arm_rows:
        for other in args.arms:
            if other == "A_default":
                continue
            diffs = task_level_paired_differences(arm_rows["A_default"], arm_rows[other])
            contrasts[f"A_default -> {other}"] = {
                "paired_permutation": paired_permutation_test(diffs, seed=42),
                "cluster_bootstrap_ci": cluster_bootstrap_ci(diffs, seed=42),
            }
    if "B1_think_on_t02" in arm_rows:
        for other in ("I_active", "I_gate_off", "I_sham"):
            if other in arm_rows:
                diffs = task_level_paired_differences(arm_rows["B1_think_on_t02"], arm_rows[other])
                contrasts[f"B1_think_on_t02 -> {other}"] = {
                    "paired_permutation": paired_permutation_test(diffs, seed=42),
                    "cluster_bootstrap_ci": cluster_bootstrap_ci(diffs, seed=42),
                }

    final = {
        "suite": "MALA-02-additive-v0.1",
        "split": args.split,
        "model": args.model,
        "n_tasks": len(tasks),
        "repeats": args.repeats,
        "arms": arm_reports,
        "empirical_reach": empirical_reach(arm_rows),
        "accuracy_cost_curve": accuracy_cost_curve(arm_rows),
        "paired_contrasts": contrasts,
    }
    report_path = out_root / f"m8_{args.split}_report.json"
    report_path.write_text(json.dumps(final, indent=2) + "\n", encoding="utf-8")
    print(f"M8_REPORT={report_path}", flush=True)


if __name__ == "__main__":
    main()
