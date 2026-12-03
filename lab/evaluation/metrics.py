"""Failure taxonomy, all-attempt vs evaluable-only rates, and decoding reach curves (M1/M2)."""
from __future__ import annotations

from collections import Counter
from typing import Any


def classify_failure(row: dict[str, Any], trajectory: dict[str, Any] | None = None) -> str:
    """Classify a MALA-01 attempt row into a mutually exclusive outcome category."""
    if row.get("operational_pass"):
        return "operational_pass"
    agent = row.get("agent") or {}
    if agent.get("timeout"):
        return "agent_timeout"
    if row.get("error") or row.get("trajectory_error"):
        return "infrastructure_error"
    if not row.get("evaluable"):
        traj_stats = row.get("trajectory") or {}
        if traj_stats.get("unresolved", 0) > 0:
            return "unresolved_journal_action"
        return "infrastructure_error"
    if agent.get("code") == 4:
        return "step_budget_or_repeat_halt_correct_patch" if row.get("functional_pass") else "step_budget_or_repeat_halt"
    if trajectory is not None:
        msgs = trajectory.get("messages") or []
        assistant_msgs = [m for m in msgs if isinstance(m, dict) and m.get("role") == "assistant"]
        traj_stats = trajectory.get("stats") or {}
        if assistant_msgs and all(not (m.get("content") or "").strip() and not m.get("tool_calls") for m in assistant_msgs):
            return "empty_assistant_reply"
        if traj_stats.get("toolCalls", 0) == 0:
            return "no_tool_calls"
    if row.get("functional_pass"):
        return "functional_pass_non_operational"
    return "oracle_mismatch"


def summarize_attempts(
    rows: list[dict[str, Any]],
    trajectories_by_key: dict[tuple[str, int], dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Compute M1/SPEC-012 all-attempt, evaluable-only, functional, and failure-taxonomy metrics."""
    n = len(rows)
    ev = sum(1 for r in rows if r.get("evaluable"))
    op = sum(1 for r in rows if r.get("operational_pass"))
    fp = sum(1 for r in rows if r.get("functional_pass"))
    infra = sum(1 for r in rows if r.get("status") == "infrastructure_error")

    taxonomy: Counter[str] = Counter()
    wall_total = 0.0
    verify_total = 0.0
    est_tokens_total = 0
    for r in rows:
        key = (str(r.get("task")), int(r.get("repeat", 0)))
        traj = trajectories_by_key.get(key) if trajectories_by_key else None
        taxonomy[classify_failure(r, traj)] += 1
        wall_total += float((r.get("agent") or {}).get("seconds", 0.0))
        verify_total += float((r.get("verification") or {}).get("seconds", 0.0))
        est_tokens_total += int((r.get("trajectory") or {}).get("estimatedTokens", 0))

    return {
        "attempts": n,
        "evaluable": ev,
        "operational_passes": op,
        "functional_passes": fp,
        "infrastructure_errors": infra,
        "all_attempt_rate": (op / n) if n else None,
        "evaluable_rate": (op / ev) if ev else None,
        "functional_rate": (fp / n) if n else None,
        "total_agent_wall_seconds": wall_total,
        "total_verify_wall_seconds": verify_total,
        "total_estimated_transcript_tokens": est_tokens_total,
        "estimated_tokens_are_not_sampled_tokens": True,
        "failure_taxonomy": dict(sorted(taxonomy.items())),
    }


def empirical_reach(portfolio_runs: dict[str, list[dict[str, Any]]]) -> dict[str, Any]:
    """Measure empirical reach across a predeclared decoding portfolio (M2).

    Distinguishes single-attempt success per decoding config from union reach
    (fraction of unique tasks solved by at least one attempt across the portfolio).
    Reach is explicitly tagged as a finite-sampling estimate, not a theoretical bound.
    """
    all_tasks: set[str] = set()
    solved_any: set[str] = set()
    per_config: dict[str, dict[str, Any]] = {}

    for cfg_name, rows in sorted(portfolio_runs.items()):
        tasks_in_cfg = {str(r["task"]) for r in rows}
        all_tasks.update(tasks_in_cfg)
        solved_cfg = {str(r["task"]) for r in rows if r.get("operational_pass")}
        solved_any.update(solved_cfg)
        summary = summarize_attempts(rows)
        per_config[cfg_name] = {
            "attempts": summary["attempts"],
            "single_attempt_operational_rate": summary["all_attempt_rate"],
            "unique_tasks_attempted": len(tasks_in_cfg),
            "unique_tasks_solved": len(solved_cfg),
            "total_agent_wall_seconds": summary["total_agent_wall_seconds"],
        }

    total_tasks = len(all_tasks)
    return {
        "estimate_type": "finite_sampling_empirical_reach_not_theoretical_bound",
        "portfolio_size": len(portfolio_runs),
        "unique_tasks": total_tasks,
        "tasks_solved_by_portfolio": len(solved_any),
        "empirical_reach_rate": (len(solved_any) / total_tasks) if total_tasks else None,
        "per_config": per_config,
    }


def accuracy_cost_curve(arm_runs: dict[str, list[dict[str, Any]]]) -> list[dict[str, Any]]:
    """Build an ordered accuracy-vs-wall-cost table for decoding/intervention arms."""
    points: list[dict[str, Any]] = []
    for arm, rows in sorted(arm_runs.items()):
        s = summarize_attempts(rows)
        n = s["attempts"]
        points.append(
            {
                "arm": arm,
                "attempts": n,
                "all_attempt_operational_rate": s["all_attempt_rate"],
                "functional_rate": s["functional_rate"],
                "mean_agent_wall_seconds": (s["total_agent_wall_seconds"] / n) if n else None,
                "mean_estimated_transcript_tokens": (
                    s["total_estimated_transcript_tokens"] / n
                )
                if n
                else None,
            }
        )
    points.sort(key=lambda p: (p["mean_agent_wall_seconds"] or 0.0, p["arm"]))
    return points
