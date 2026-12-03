"""Sealed holdout manifest freezing and train/dev/holdout disjointness checks."""
from __future__ import annotations

from dataclasses import asdict, dataclass
import hashlib
import json
from typing import Any


@dataclass(frozen=True)
class HoldoutManifest:
    schema: str
    manifest_id: str
    protocol_version: str
    baseline_config_sha256: str
    analysis_script_sha256: str
    primary_contrast: str
    noninferiority_margin: float
    tasks: tuple[dict[str, Any], ...]
    manifest_sha256: str

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["tasks"] = list(self.tasks)
        return d


def _digest_body(body: dict[str, Any]) -> str:
    raw = json.dumps(body, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def create_sealed_holdout_manifest(
    manifest_id: str,
    protocol_version: str,
    baseline_config_sha256: str,
    analysis_script_sha256: str,
    primary_contrast: str,
    noninferiority_margin: float,
    tasks: list[dict[str, Any]],
) -> HoldoutManifest:
    if not tasks:
        raise ValueError("holdout manifest must contain at least one task")
    task_ids = [str(t["id"]) for t in tasks]
    if len(set(task_ids)) != len(task_ids):
        raise ValueError("duplicate task IDs in holdout manifest")
    body = {
        "schema": "mala-holdout-manifest/1",
        "manifest_id": manifest_id,
        "protocol_version": protocol_version,
        "baseline_config_sha256": baseline_config_sha256,
        "analysis_script_sha256": analysis_script_sha256,
        "primary_contrast": primary_contrast,
        "noninferiority_margin": noninferiority_margin,
        "tasks": tasks,
    }
    return HoldoutManifest(
        schema=body["schema"],
        manifest_id=manifest_id,
        protocol_version=protocol_version,
        baseline_config_sha256=baseline_config_sha256,
        analysis_script_sha256=analysis_script_sha256,
        primary_contrast=primary_contrast,
        noninferiority_margin=noninferiority_margin,
        tasks=tuple(tasks),
        manifest_sha256=_digest_body(body),
    )


def verify_holdout_manifest(manifest_dict: dict[str, Any]) -> bool:
    if manifest_dict.get("schema") != "mala-holdout-manifest/1":
        return False
    expected = manifest_dict.get("manifest_sha256")
    if not isinstance(expected, str):
        return False
    body = {k: v for k, v in manifest_dict.items() if k != "manifest_sha256"}
    return _digest_body(body) == expected


def assert_split_disjointness(
    train_task_ids: set[str],
    dev_task_ids: set[str],
    holdout_task_ids: set[str],
) -> None:
    """Fail closed if any task appears across train, dev, and sealed holdout splits."""
    td = train_task_ids & dev_task_ids
    th = train_task_ids & holdout_task_ids
    dh = dev_task_ids & holdout_task_ids
    if td or th or dh:
        raise ValueError(
            f"data split leakage detected: train∩dev={sorted(td)}, "
            f"train∩holdout={sorted(th)}, dev∩holdout={sorted(dh)}"
        )
