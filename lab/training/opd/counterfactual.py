"""Larger-teacher OPD alignment guard and counterfactual intervention estimator (M6).

Enforces SPEC-012 §4 & §5:
- Refuses to label chat-text or top-k logprobs as exact full-vocabulary forward KL.
- Estimates paired intervention value delta(s, a') = E[R | do(a')] - E[R | do(a)]
  from cloned replay states with matched budget and task-level clustering.
- Supports episode-level randomized guard evaluation against the student's actual policy.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
import math
import random
from typing import Any

TEACHER_CHANNELS = ("full_vocab_logits", "topk_logprobs", "chat_text_feedback")


@dataclass(frozen=True)
class PairedCounterfactualTrial:
    task_id: str
    state_id: str
    branch_seed: int
    baseline_reward: float
    intervention_reward: float
    baseline_cost: float
    intervention_cost: float
    matched_budget: bool
    matched_permissions: bool


def check_opd_vocabulary_alignment(
    teacher_tokenizer_digest: str,
    student_tokenizer_digest: str,
    teacher_vocab_size: int,
    student_vocab_size: int,
    teacher_channel: str,
) -> dict[str, Any]:
    """Validate whether exact full-vocabulary forward KL OPD is mathematically valid."""
    if teacher_channel not in TEACHER_CHANNELS:
        raise ValueError(f"unknown teacher_channel: {teacher_channel!r}")
    if teacher_vocab_size < 1 or student_vocab_size < 1:
        raise ValueError("vocab sizes must be positive")

    exact_vocab_match = (
        teacher_tokenizer_digest == student_tokenizer_digest
        and teacher_vocab_size == student_vocab_size
    )
    if teacher_channel == "full_vocab_logits" and exact_vocab_match:
        return {
            "exact_forward_kl_allowed": True,
            "required_arm_label": "arm_G_exact_full_vocab_opd",
            "reason": "matched tokenizer digest, vocab size, and full-vocabulary logits",
        }
    if teacher_channel == "chat_text_feedback":
        return {
            "exact_forward_kl_allowed": False,
            "required_arm_label": "arm_G_text_teacher_feedback",
            "reason": "chat text cannot compute exact full-vocabulary forward KL; must be named separately",
        }
    if teacher_channel == "topk_logprobs":
        return {
            "exact_forward_kl_allowed": False,
            "required_arm_label": "arm_G_topk_approx_opd",
            "reason": "top-k logprobs are insufficient for exact full-vocabulary forward KL",
        }
    return {
        "exact_forward_kl_allowed": False,
        "required_arm_label": "arm_G_cross_tokenizer_aligned_objective",
        "reason": "teacher and student tokenizers/vocabularies differ; explicit aligned objective required",
    }


def estimate_intervention_value(trials: list[PairedCounterfactualTrial]) -> dict[str, Any]:
    """Estimate paired task-clustered intervention value delta(s, a') and uncertainty."""
    if not trials:
        raise ValueError("trials must be non-empty")
    for t in trials:
        if not t.matched_budget or not t.matched_permissions:
            raise ValueError(
                f"invalid counterfactual trial {t.state_id}: budget and permissions must match"
            )

    by_task: dict[str, list[float]] = defaultdict(list)
    cost_by_task: dict[str, list[float]] = defaultdict(list)
    for t in trials:
        by_task[t.task_id].append(t.intervention_reward - t.baseline_reward)
        cost_by_task[t.task_id].append(t.intervention_cost - t.baseline_cost)

    task_deltas = [sum(v) / len(v) for _, v in sorted(by_task.items())]
    task_cost_deltas = [sum(v) / len(v) for _, v in sorted(cost_by_task.items())]
    k = len(task_deltas)
    mean_delta = sum(task_deltas) / k
    mean_cost_delta = sum(task_cost_deltas) / k
    if k > 1:
        var = sum((x - mean_delta) ** 2 for x in task_deltas) / (k - 1)
        se = math.sqrt(var / k)
    else:
        se = None

    return {
        "n_trials": len(trials),
        "n_tasks": k,
        "delta_reward": mean_delta,
        "task_clustered_se": se,
        "delta_cost": mean_cost_delta,
        "note": "intervention value on cloned states; not causal proof of individual token credit",
    }


def assign_randomized_guard_episodes(
    task_ids: list[str],
    seed: int,
) -> dict[str, str]:
    """Balanced episode-level randomization assigning tasks to guard_enabled vs student_baseline."""
    if len(set(task_ids)) != len(task_ids) or not task_ids:
        raise ValueError("task_ids must be non-empty and unique")
    ordered = sorted(task_ids)
    rng = random.Random(seed)
    rng.shuffle(ordered)
    half = len(ordered) // 2
    assignment: dict[str, str] = {}
    for i, tid in enumerate(ordered):
        assignment[tid] = "guard_enabled" if i < half else "student_baseline"
    return assignment
