"""Lifecycle cost, break-even amortization, and expected net utility (SPEC-012 §7)."""
from __future__ import annotations

from dataclasses import dataclass
import math


@dataclass(frozen=True)
class BreakEvenResult:
    amortizable: bool
    fixed_cost: float
    per_episode_savings: float
    min_episodes_n: int | None
    reason: str


def break_even_episodes(
    teacher_cost: float,
    adaptation_cost: float,
    validation_cost: float,
    baseline_episode_cost: float,
    adapted_episode_cost: float,
) -> BreakEvenResult:
    """Compute break-even episode count N > (teacher + adaptation + validation)/(c0 - c1).

    Applies when success rates are equal and ``c0 - c1 > 0``.
    """
    for name, val in (
        ("teacher_cost", teacher_cost),
        ("adaptation_cost", adaptation_cost),
        ("validation_cost", validation_cost),
        ("baseline_episode_cost", baseline_episode_cost),
        ("adapted_episode_cost", adapted_episode_cost),
    ):
        if val < 0 or not math.isfinite(val):
            raise ValueError(f"{name} must be finite and non-negative")
    fixed = teacher_cost + adaptation_cost + validation_cost
    savings = baseline_episode_cost - adapted_episode_cost
    if savings <= 0.0:
        return BreakEvenResult(
            amortizable=False,
            fixed_cost=fixed,
            per_episode_savings=savings,
            min_episodes_n=None,
            reason="no positive per-episode savings (c0 - c1 <= 0)",
        )
    if fixed == 0.0:
        return BreakEvenResult(
            amortizable=True,
            fixed_cost=0.0,
            per_episode_savings=savings,
            min_episodes_n=1,
            reason="zero fixed cost with positive per-episode savings",
        )
    # Strict inequality N > fixed / savings
    n = int(math.floor(fixed / savings)) + 1
    return BreakEvenResult(
        amortizable=True,
        fixed_cost=fixed,
        per_episode_savings=savings,
        min_episodes_n=n,
        reason="positive savings; requires measured task recurrence >= min_episodes_n",
    )


def cost_per_verified_success(total_cost_all_attempts: float, verified_successes: int) -> float | None:
    """Total cost divided by independently verified operational passes (including failed attempts)."""
    if total_cost_all_attempts < 0 or not math.isfinite(total_cost_all_attempts):
        raise ValueError("total_cost_all_attempts must be finite and non-negative")
    if verified_successes < 0:
        raise ValueError("verified_successes must be non-negative")
    if verified_successes == 0:
        return None
    return total_cost_all_attempts / verified_successes


def expected_net_utility(
    success_rate: float,
    value_per_success: float,
    mean_attempt_cost: float,
    amortized_fixed_cost_per_episode: float = 0.0,
) -> float:
    """Expected net utility per episode when arms differ in both success rate and cost."""
    if not (0.0 <= success_rate <= 1.0):
        raise ValueError("success_rate must be in [0, 1]")
    return (success_rate * value_per_success) - mean_attempt_cost - amortized_fixed_cost_per_episode
