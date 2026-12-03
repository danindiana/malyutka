"""Task-scoped conditional adapter session (M9) and destination selector (M10).

Enforces MODEL-SYLLABUS.md §2 M9/M10:
- Immutable base weights verified cryptographically before and after every task.
- Automatic per-task reset so task-scoped deltas never bleed across tasks.
- Explicit generator latency/storage cost accounting alongside fixed-LoRA,
  random-routed, and no-adapter controls.
- Destination selector comparing fixed destination baselines against learned/policy
  selection under matched retention and utility constraints.
"""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
import math
from typing import Any

ADAPTER_CONTROL_MODES = ("hyperthink", "fixed_lora", "random_routed", "no_adapter")
DESTINATIONS = (
    "context",
    "memory",
    "executable_code",
    "persistent_weights",
    "task_adapter",
    "compiled_operator",
)


@dataclass(frozen=True)
class TaskScopedDelta:
    task_id: str
    mode: str
    layer_deltas: dict[str, tuple[float, ...]]
    generator_latency_seconds: float
    storage_bytes: int
    training_cost_usd: float = 0.0


def _digest_weights(weights: dict[str, list[float]]) -> str:
    canon = {k: [repr(float(x)) for x in v] for k, v in sorted(weights.items())}
    return hashlib.sha256(json.dumps(canon, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


class TaskScopedAdapterSession:
    """Applies a task-scoped parameter delta onto an immutable base, resetting on exit."""

    def __init__(self, base_weights: dict[str, list[float]]) -> None:
        self._base = {k: list(v) for k, v in base_weights.items()}
        self.base_digest = _digest_weights(self._base)
        self._active_task: str | None = None
        self._working: dict[str, list[float]] | None = None
        self.history: list[dict[str, Any]] = []

    def begin_task(self, delta: TaskScopedDelta) -> dict[str, list[float]]:
        if self._active_task is not None:
            raise RuntimeError(f"previous task {self._active_task!r} was not reset before starting {delta.task_id!r}")
        if delta.mode not in ADAPTER_CONTROL_MODES:
            raise ValueError(f"unknown adapter control mode: {delta.mode!r}")
        if delta.generator_latency_seconds < 0 or delta.storage_bytes < 0:
            raise ValueError("costs must be non-negative")
        if _digest_weights(self._base) != self.base_digest:
            raise RuntimeError("immutable base weights corrupted")

        working = {k: list(v) for k, v in self._base.items()}
        if delta.mode != "no_adapter":
            for layer, vec in delta.layer_deltas.items():
                if layer not in working:
                    raise ValueError(f"unknown layer {layer!r}")
                if len(vec) != len(working[layer]):
                    raise ValueError(f"shape mismatch for layer {layer!r}")
                if any(not math.isfinite(x) for x in vec):
                    raise ValueError(f"non-finite adapter delta in layer {layer!r}")
                working[layer] = [b + d for b, d in zip(working[layer], vec)]
        self._active_task = delta.task_id
        self._working = working
        self.history.append(
            {
                "task_id": delta.task_id,
                "mode": delta.mode,
                "generator_latency_seconds": delta.generator_latency_seconds,
                "storage_bytes": delta.storage_bytes,
                "training_cost_usd": delta.training_cost_usd,
                "active_digest": _digest_weights(working),
            }
        )
        return {k: list(v) for k, v in working.items()}

    def end_task(self) -> str:
        """Reset active task delta and verify base weights remain bit-exact."""
        if self._active_task is None:
            raise RuntimeError("no active task to reset")
        self._active_task = None
        self._working = None
        current = _digest_weights(self._base)
        if current != self.base_digest:
            raise RuntimeError("base weight immutability violated after task reset")
        return current


@dataclass(frozen=True)
class DestinationCandidate:
    destination: str
    candidate_id: str
    expected_success_rate: float
    retention_drop: float
    mean_episode_cost: float
    amortized_fixed_cost: float
    security_invariants_ok: bool


def select_destination_policy(
    candidates: list[DestinationCandidate],
    value_per_success: float,
    max_retention_drop: float = 0.02,
) -> dict[str, Any]:
    """Rank destination candidates by net utility while enforcing retention and security gates (M10).

    Logs both selected and rejected candidates so negative results are always retained.
    """
    if not candidates:
        raise ValueError("candidates must be non-empty")
    eligible: list[dict[str, Any]] = []
    rejected: list[dict[str, Any]] = []

    for c in candidates:
        if c.destination not in DESTINATIONS:
            raise ValueError(f"unknown destination: {c.destination!r}")
        net_u = (c.expected_success_rate * value_per_success) - c.mean_episode_cost - c.amortized_fixed_cost
        entry = {
            "destination": c.destination,
            "candidate_id": c.candidate_id,
            "expected_net_utility": net_u,
            "retention_drop": c.retention_drop,
            "security_invariants_ok": c.security_invariants_ok,
        }
        reasons: list[str] = []
        if not c.security_invariants_ok:
            reasons.append("security_invariant_violation")
        if c.retention_drop > max_retention_drop:
            reasons.append(f"retention_drop({c.retention_drop:.4f})>max({max_retention_drop:.4f})")
        if reasons:
            entry["rejection_reasons"] = reasons
            rejected.append(entry)
        else:
            eligible.append(entry)

    eligible.sort(key=lambda x: (-x["expected_net_utility"], x["candidate_id"]))
    return {
        "selected": eligible[0] if eligible else None,
        "eligible_ranked": eligible,
        "rejected": rejected,
    }
