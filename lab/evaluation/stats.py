"""Task-clustered paired statistical analysis for MALA-01 / M11 confirmatory evaluation.

Repetitions are clustered by underlying task ID so repeated attempts or 24
oracle assertions are never miscounted as independent statistical observations.
"""
from __future__ import annotations

from collections import defaultdict
import itertools
import math
import random
from typing import Any


def task_level_paired_differences(
    baseline_rows: list[dict[str, Any]],
    candidate_rows: list[dict[str, Any]],
    metric_key: str = "operational_pass",
) -> dict[str, float]:
    """Compute paired task-level mean differences (candidate - baseline).

    Requires the exact same set of task IDs in both arms; fails closed otherwise.
    """
    base_by_task: dict[str, list[float]] = defaultdict(list)
    cand_by_task: dict[str, list[float]] = defaultdict(list)
    for r in baseline_rows:
        base_by_task[str(r["task"])].append(1.0 if r.get(metric_key) else 0.0)
    for r in candidate_rows:
        cand_by_task[str(r["task"])].append(1.0 if r.get(metric_key) else 0.0)

    if set(base_by_task.keys()) != set(cand_by_task.keys()):
        raise ValueError("baseline and candidate must cover identical task IDs for paired analysis")
    if not base_by_task:
        raise ValueError("empty task set")

    diffs: dict[str, float] = {}
    for task_id in sorted(base_by_task):
        b_mean = sum(base_by_task[task_id]) / len(base_by_task[task_id])
        c_mean = sum(cand_by_task[task_id]) / len(cand_by_task[task_id])
        diffs[task_id] = c_mean - b_mean
    return diffs


def paired_permutation_test(
    task_diffs: dict[str, float],
    n_resamples: int = 10000,
    seed: int = 0,
    exact_threshold: int = 14,
) -> dict[str, Any]:
    """Two-sided paired sign-flip permutation test over task-level differences."""
    values = [task_diffs[k] for k in sorted(task_diffs)]
    k = len(values)
    if k == 0:
        raise ValueError("task_diffs must be non-empty")
    obs = sum(values) / k
    abs_obs = abs(obs)

    if k <= exact_threshold:
        total = 1 << k
        extreme = 0
        for signs in itertools.product((-1.0, 1.0), repeat=k):
            stat = sum(s * v for s, v in zip(signs, values)) / k
            if abs(stat) >= abs_obs - 1e-12:
                extreme += 1
        p_val = extreme / total
        mode = "exact"
        draws = total
    else:
        rng = random.Random(seed)
        extreme = 0
        for _ in range(n_resamples):
            stat = sum((1.0 if rng.getrandbits(1) else -1.0) * v for v in values) / k
            if abs(stat) >= abs_obs - 1e-12:
                extreme += 1
        p_val = (extreme + 1) / (n_resamples + 1)
        mode = "monte_carlo"
        draws = n_resamples

    return {
        "n_tasks": k,
        "mean_difference": obs,
        "p_value_two_sided": p_val,
        "mode": mode,
        "draws": draws,
    }


def cluster_bootstrap_ci(
    task_diffs: dict[str, float],
    alpha: float = 0.05,
    n_boot: int = 5000,
    seed: int = 0,
) -> dict[str, Any]:
    """Percentile cluster bootstrap CI over task-level paired differences."""
    if not (0.0 < alpha < 1.0):
        raise ValueError("alpha must lie in (0, 1)")
    values = [task_diffs[k] for k in sorted(task_diffs)]
    k = len(values)
    if k == 0:
        raise ValueError("task_diffs must be non-empty")
    rng = random.Random(seed)
    means: list[float] = []
    for _ in range(n_boot):
        sample = [values[rng.randrange(k)] for _ in range(k)]
        means.append(sum(sample) / k)
    means.sort()
    lo_idx = max(0, int(math.floor((alpha / 2.0) * n_boot)))
    hi_idx = min(n_boot - 1, int(math.ceil((1.0 - alpha / 2.0) * n_boot)) - 1)
    return {
        "n_tasks": k,
        "point_estimate": sum(values) / k,
        "ci_low": means[lo_idx],
        "ci_high": means[hi_idx],
        "alpha": alpha,
        "n_boot": n_boot,
    }


def noninferiority_check(
    ci_result: dict[str, Any],
    margin: float = 0.02,
    preregistered_power_checked: bool = False,
) -> dict[str, Any]:
    """Evaluate non-inferiority gate ``ci_low >= -margin`` (SPEC-012 §6).

    Explicitly refuses to treat an unpreregistered provisional 2pp margin as a
    confirmatory approval gate.
    """
    if margin <= 0.0:
        raise ValueError("noninferiority margin must be positive")
    passed_numeric = float(ci_result["ci_low"]) >= -margin
    return {
        "margin": margin,
        "ci_low": ci_result["ci_low"],
        "passes_numeric_bound": passed_numeric,
        "preregistered_power_checked": preregistered_power_checked,
        "confirmatory_eligible": bool(passed_numeric and preregistered_power_checked),
    }
