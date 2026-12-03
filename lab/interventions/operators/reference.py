"""Narrow harmless reference operators and gated ablation harness (M8).

Enforces MODEL-SYLLABUS.md §2 M8:
- Deterministic reference code first (no authority escalation, pure data checks).
- Explicit distinction between a harness-side external function and a compiled
  internal operator.
- Mandatory ablation modes: ``active``, ``gate_off``, ``sham``, ``no_operator``.
"""
from __future__ import annotations

import ast
from dataclasses import dataclass
import json
import math
import time
from typing import Any, Callable

ABLATION_MODES = ("active", "gate_off", "sham", "no_operator")


@dataclass(frozen=True)
class OperatorOutcome:
    operator_name: str
    mode: str
    active: bool
    result: Any
    wall_seconds: float
    authority_unchanged: bool = True


def detect_repeated_actions(
    actions: list[dict[str, Any]],
    window: int = 3,
    threshold: int = 3,
) -> dict[str, Any]:
    """Detect repeated identical tool+args proposals over the trailing window."""
    if window < 1 or threshold < 2 or threshold > window:
        raise ValueError("require 2 <= threshold <= window")
    tail = actions[-window:]
    sigs = [
        json.dumps(
            {"tool": a.get("tool"), "args": a.get("args")},
            sort_keys=True,
            separators=(",", ":"),
        )
        for a in tail
    ]
    counts: dict[str, int] = {}
    for s in sigs:
        counts[s] = counts.get(s, 0) + 1
    max_rep = max(counts.values(), default=0)
    return {
        "repeated": max_rep >= threshold,
        "max_repeat_in_window": max_rep,
        "window_size": len(tail),
    }


def validate_structured_tool_call(
    call: dict[str, Any],
    allowed_tools: dict[str, set[str]],
) -> dict[str, Any]:
    """Validate a model-proposed tool call against an explicit allowlist of tool names & arg keys."""
    if not isinstance(call, dict):
        return {"valid": False, "reason": "call must be a JSON object"}
    name = call.get("name")
    args = call.get("args")
    if not isinstance(name, str) or name not in allowed_tools:
        return {"valid": False, "reason": f"tool {name!r} not in allowlist"}
    if not isinstance(args, dict):
        return {"valid": False, "reason": "args must be a JSON object"}
    unknown = sorted(set(args.keys()) - allowed_tools[name])
    if unknown:
        return {"valid": False, "reason": f"unexpected arg keys: {unknown}"}
    return {"valid": True, "reason": "ok"}


def verify_bounded_arithmetic(
    expression: str,
    expected_value: float,
    tol: float = 1e-9,
    max_nodes: int = 64,
    max_abs_value: float = 1e12,
) -> dict[str, Any]:
    """Safely verify a pure arithmetic expression using a strict AST evaluator (no eval)."""
    if len(expression) > 256:
        raise ValueError("expression exceeds maximum length")
    tree = ast.parse(expression, mode="eval")
    nodes = list(ast.walk(tree))
    if len(nodes) > max_nodes:
        raise ValueError("expression exceeds AST node budget")

    def _eval(node: ast.AST) -> float:
        if isinstance(node, ast.Expression):
            return _eval(node.body)
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)) and not isinstance(node.value, bool):
            val = float(node.value)
        elif isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub)):
            v = _eval(node.operand)
            val = +v if isinstance(node.op, ast.UAdd) else -v
        elif isinstance(node, ast.BinOp):
            left = _eval(node.left)
            right = _eval(node.right)
            if isinstance(node.op, ast.Add):
                val = left + right
            elif isinstance(node.op, ast.Sub):
                val = left - right
            elif isinstance(node.op, ast.Mult):
                val = left * right
            elif isinstance(node.op, ast.Div):
                if right == 0.0:
                    raise ZeroDivisionError("division by zero")
                val = left / right
            elif isinstance(node.op, ast.FloorDiv):
                if right == 0.0:
                    raise ZeroDivisionError("floor division by zero")
                val = left // right
            elif isinstance(node.op, ast.Mod):
                if right == 0.0:
                    raise ZeroDivisionError("modulo by zero")
                val = left % right
            elif isinstance(node.op, ast.Pow):
                if abs(right) > 12 or abs(left) > 1e4:
                    raise ValueError("exponentiation outside safe bounds")
                val = left ** right
            else:
                raise ValueError(f"disallowed binary operator: {type(node.op).__name__}")
        else:
            raise ValueError(f"disallowed AST node: {type(node).__name__}")
        if not math.isfinite(val) or abs(val) > max_abs_value:
            raise ValueError("arithmetic result out of safe bounds")
        return val

    actual = _eval(tree)
    return {
        "expression": expression,
        "actual": actual,
        "expected": float(expected_value),
        "matches": abs(actual - float(expected_value)) <= tol,
    }


class GatedOperatorHarness:
    """Runs an operator under active / gate_off / sham / no_operator ablation controls."""

    def __init__(
        self,
        name: str,
        fn: Callable[..., Any],
        sham_fn: Callable[..., Any] | None = None,
    ) -> None:
        self.name = name
        self._fn = fn
        self._sham_fn = sham_fn or (lambda *a, **kw: {"sham": True})

    def run(self, mode: str, *args: Any, **kwargs: Any) -> OperatorOutcome:
        if mode not in ABLATION_MODES:
            raise ValueError(f"unknown ablation mode: {mode!r}")
        t0 = time.monotonic()
        if mode == "active":
            res = self._fn(*args, **kwargs)
            active = True
        elif mode == "sham":
            res = self._sham_fn(*args, **kwargs)
            active = False
        else:
            res = None
            active = False
        dt = time.monotonic() - t0
        return OperatorOutcome(
            operator_name=self.name,
            mode=mode,
            active=active,
            result=res,
            wall_seconds=dt,
            authority_unchanged=True,
        )
