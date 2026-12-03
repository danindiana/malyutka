"""SDPO multi-turn hindsight feedback conditioning and chronology validator (M5).

Implements M5 requirements from MODEL-SYLLABUS.md (A01-A05):
- Distinct from OPSD (uses verified environmental/compiler/test feedback rather
  than static ground-truth solutions alone).
- Preserves the exact visited student prefix ``y_<t`` at turn ``t``.
- Supports controlled comparison across ``no_feedback``, ``raw_demonstration``,
  and ``compressed_hindsight`` arms under matched char/information budgets.
- Trains on both failure and success trajectories while enforcing that privileged
  hindsight never enters deployed student inference inputs.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

FEEDBACK_ARMS = ("no_feedback", "raw_demonstration", "compressed_hindsight")


@dataclass(frozen=True)
class TurnHindsightSample:
    task_id: str
    run_id: str
    turn_index: int
    arm: str
    trajectory_succeeded: bool
    student_prefix_messages: tuple[dict[str, Any], ...]
    teacher_privileged_context: str
    feedback_available_at_step: int
    feedback_chars: int
    char_budget: int


def compress_environmental_feedback(
    compiler_or_test_output: str,
    max_chars: int = 512,
) -> str:
    """Deterministically compress raw compiler/test diagnostics to a bounded budget.

    Prioritizes error/assertion/traceback lines over verbose passing output.
    """
    if max_chars < 16:
        raise ValueError("max_chars must be >= 16")
    lines = [ln.strip() for ln in compiler_or_test_output.splitlines() if ln.strip()]
    priority_keys = ("error", "fail", "assert", "traceback", "exception", "expected", "mismatch")
    high = [ln for ln in lines if any(k in ln.lower() for k in priority_keys)]
    rest = [ln for ln in lines if ln not in high]
    selected = high + rest
    joined = "\n".join(selected)
    if len(joined) <= max_chars:
        return joined
    return joined[: max_chars - 3].rstrip() + "..."


def build_sdpo_turn_sample(
    task_id: str,
    run_id: str,
    messages: list[dict[str, Any]],
    turn_index: int,
    arm: str,
    trajectory_succeeded: bool,
    environmental_feedback: str,
    feedback_available_at_step: int,
    char_budget: int = 512,
) -> TurnHindsightSample:
    """Construct one turn-local SDPO sample preserving exact student prefix and chronology."""
    if arm not in FEEDBACK_ARMS:
        raise ValueError(f"unknown SDPO feedback arm: {arm!r}")
    if turn_index < 0 or turn_index >= len(messages):
        raise ValueError(f"turn_index {turn_index} out of range for {len(messages)} messages")
    if feedback_available_at_step < turn_index:
        raise ValueError(
            f"chronology violation: feedback_available_at_step ({feedback_available_at_step}) < turn_index ({turn_index})"
        )

    prefix = tuple(messages[: turn_index + 1])
    if arm == "no_feedback":
        priv = ""
    elif arm == "raw_demonstration":
        priv = environmental_feedback[:char_budget]
    else:
        priv = compress_environmental_feedback(environmental_feedback, max_chars=char_budget)

    # Ensure privileged hindsight is NOT already embedded in the student prefix.
    if priv:
        prefix_blob = "\n".join(str(m.get("content", "")) for m in prefix)
        if priv in prefix_blob:
            raise ValueError("privileged hindsight text already present in student inference prefix")

    return TurnHindsightSample(
        task_id=task_id,
        run_id=run_id,
        turn_index=turn_index,
        arm=arm,
        trajectory_succeeded=trajectory_succeeded,
        student_prefix_messages=prefix,
        teacher_privileged_context=priv,
        feedback_available_at_step=feedback_available_at_step,
        feedback_chars=len(priv),
        char_budget=char_budget,
    )


def validate_sdpo_batch(samples: list[TurnHindsightSample]) -> dict[str, Any]:
    """Verify batch contains valid chronology, bounded budgets, and tracks success/failure coverage."""
    if not samples:
        raise ValueError("SDPO batch is empty")
    successes = sum(1 for s in samples if s.trajectory_succeeded)
    failures = len(samples) - successes
    for s in samples:
        if s.feedback_available_at_step < s.turn_index:
            raise ValueError(f"chronology violation in {s.run_id} turn {s.turn_index}")
        if s.feedback_chars > s.char_budget:
            raise ValueError(f"feedback exceeded char_budget in {s.run_id}")
    return {
        "batch_size": len(samples),
        "success_samples": successes,
        "failure_samples": failures,
        "includes_failures": failures > 0,
    }
