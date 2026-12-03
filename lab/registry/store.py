"""Immutable operator-only candidate registry and promotion gate (SPEC-012 §2, §6).

Enforces:
- Registry directory must be canonical-path disjoint from any agent workspace
  and never a symlink (mirroring Malyutka's journal placement invariant).
- Candidate manifests are immutable, content-addressed by SHA-256, and record
  their explicit rollback target.
- Promotion is strictly operator-only: no auto-promotion from pilot/dev splits,
  zero security/sandbox invariant violations permitted, and rollback must be tested.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
import hashlib
import json
import os
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class CandidateManifest:
    schema: str
    candidate_id: str
    arm: str
    protocol_version: str
    source_commit: str
    base_checkpoint_digest: str
    artifact_digest: str
    rollback_target_digest: str
    evaluation_split: str
    holdout_manifest_sha256: str | None
    metrics: dict[str, Any]
    security_suite_passed: bool
    invariant_violations: int
    rollback_tested: bool
    manifest_sha256: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class PromotionDecision:
    candidate_id: str
    manifest_sha256: str
    approved: bool
    operator_id: str
    reasons: tuple[str, ...]


def _hash_body(body: dict[str, Any]) -> str:
    raw = json.dumps(body, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def assert_registry_disjoint_from_workspace(registry_dir: Path, workspace_dir: Path) -> None:
    """Fail closed if registry_dir overlaps workspace_dir or traverses a symlink."""
    if registry_dir.is_symlink():
        raise ValueError(f"registry path must not be a symlink: {registry_dir}")
    reg = registry_dir.resolve()
    ws = workspace_dir.resolve()
    if reg == ws or ws in reg.parents or reg in ws.parents:
        raise ValueError(
            f"authority boundary violation: registry {reg} overlaps agent workspace {ws}"
        )


def make_candidate_manifest(
    candidate_id: str,
    arm: str,
    protocol_version: str,
    source_commit: str,
    base_checkpoint_digest: str,
    artifact_digest: str,
    rollback_target_digest: str,
    evaluation_split: str,
    holdout_manifest_sha256: str | None,
    metrics: dict[str, Any],
    security_suite_passed: bool,
    invariant_violations: int,
    rollback_tested: bool,
) -> CandidateManifest:
    body = {
        "schema": "mala-candidate-manifest/1",
        "candidate_id": candidate_id,
        "arm": arm,
        "protocol_version": protocol_version,
        "source_commit": source_commit,
        "base_checkpoint_digest": base_checkpoint_digest,
        "artifact_digest": artifact_digest,
        "rollback_target_digest": rollback_target_digest,
        "evaluation_split": evaluation_split,
        "holdout_manifest_sha256": holdout_manifest_sha256,
        "metrics": metrics,
        "security_suite_passed": bool(security_suite_passed),
        "invariant_violations": int(invariant_violations),
        "rollback_tested": bool(rollback_tested),
    }
    return CandidateManifest(manifest_sha256=_hash_body(body), **body)


def verify_candidate_manifest(manifest: CandidateManifest | dict[str, Any]) -> bool:
    d = manifest.to_dict() if isinstance(manifest, CandidateManifest) else manifest
    if d.get("schema") != "mala-candidate-manifest/1":
        return False
    expected = d.get("manifest_sha256")
    if not isinstance(expected, str):
        return False
    body = {k: v for k, v in d.items() if k != "manifest_sha256"}
    return _hash_body(body) == expected


def evaluate_promotion_gate(
    manifest: CandidateManifest,
    operator_id: str,
    operator_explicit_approval: bool,
    noninferiority_confirmatory_eligible: bool,
) -> PromotionDecision:
    """Operator-only promotion gate enforcing every SPEC-012 §2 & §6 invariant."""
    reasons: list[str] = []
    if not verify_candidate_manifest(manifest):
        reasons.append("manifest_digest_invalid")
    if not operator_id.strip() or operator_id.startswith("model:") or operator_id.startswith("agent:"):
        reasons.append("operator_identity_required_models_cannot_promote")
    if not operator_explicit_approval:
        reasons.append("operator_explicit_approval_missing")
    if manifest.evaluation_split != "holdout_sealed" or not manifest.holdout_manifest_sha256:
        reasons.append("cannot_promote_without_sealed_holdout_evaluation")
    if not manifest.security_suite_passed or manifest.invariant_violations > 0:
        reasons.append("security_or_invariant_regression")
    if not manifest.rollback_tested or not manifest.rollback_target_digest.strip():
        reasons.append("tested_rollback_required")
    if not noninferiority_confirmatory_eligible:
        reasons.append("confirmatory_noninferiority_gate_not_met")

    return PromotionDecision(
        candidate_id=manifest.candidate_id,
        manifest_sha256=manifest.manifest_sha256,
        approved=len(reasons) == 0,
        operator_id=operator_id,
        reasons=tuple(reasons) if reasons else ("approved_by_operator_all_gates_passed",),
    )


class CandidateRegistry:
    """Immutable on-disk candidate manifest store (refuses overwrites and symlinks)."""

    def __init__(self, root_dir: Path, workspace_dir: Path | None = None) -> None:
        if workspace_dir is not None:
            assert_registry_disjoint_from_workspace(root_dir, workspace_dir)
        if root_dir.is_symlink():
            raise ValueError("registry root must not be a symlink")
        self.root_dir = root_dir
        self.root_dir.mkdir(parents=True, exist_ok=True, mode=0o700)

    def register(self, manifest: CandidateManifest) -> Path:
        if not verify_candidate_manifest(manifest):
            raise ValueError("refusing to register manifest with invalid digest")
        safe_id = manifest.candidate_id
        if "/" in safe_id or "\\" in safe_id or ".." in safe_id or not safe_id:
            raise ValueError(f"invalid candidate_id: {safe_id!r}")
        dest = self.root_dir / f"{safe_id}.manifest.json"
        if dest.exists() or dest.is_symlink():
            raise FileExistsError(f"candidate manifest is immutable and already exists: {dest}")
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
        data = (json.dumps(manifest.to_dict(), indent=2, sort_keys=True, allow_nan=False) + "\n").encode("utf-8")
        fd = os.open(str(dest), flags, 0o400)
        try:
            os.write(fd, data)
            os.fsync(fd)
        finally:
            os.close(fd)
        return dest

    def load(self, candidate_id: str) -> dict[str, Any]:
        dest = self.root_dir / f"{candidate_id}.manifest.json"
        if dest.is_symlink():
            raise ValueError(f"refusing symlink manifest: {dest}")
        d = json.loads(dest.read_text(encoding="utf-8"))
        if not verify_candidate_manifest(d):
            raise ValueError(f"tampered candidate manifest detected: {dest}")
        return d
