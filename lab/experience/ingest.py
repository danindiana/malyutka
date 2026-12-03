"""Ingest MALA-01 run directories into append-only experience/1 JSONL sidecars."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
from typing import Any

from .schema import (
    EXPERIENCE_SCHEMA,
    ExperienceRecord,
    validate_experience_record,
)


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def hash_workspace_tree(workspace_dir: Path) -> dict[str, str]:
    """Deterministically hash all regular files in a workspace; refuse symlinks."""
    root = workspace_dir.resolve()
    hashes: dict[str, str] = {}
    if not root.exists():
        return hashes
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        dirnames.sort()
        filenames.sort()
        cur = Path(dirpath)
        for d in dirnames:
            p = cur / d
            if p.is_symlink():
                raise ValueError(f"refusing symlink directory in workspace: {p}")
        for name in filenames:
            p = cur / name
            if p.is_symlink():
                raise ValueError(f"refusing symlink file in workspace: {p}")
            if not p.is_file():
                continue
            rel = p.relative_to(root).as_posix()
            hashes[rel] = sha256_bytes(p.read_bytes())
    return hashes


def ingest_mala01_attempt(
    attempt_dir: Path,
    manifest: dict[str, Any],
    experiment_id: str,
    source_commit: str,
    split: str = "dev",
) -> ExperienceRecord:
    """Convert one completed MALA-01 attempt directory into an experience/1 record."""
    result = json.loads((attempt_dir / "result.json").read_text(encoding="utf-8"))
    fixture = json.loads((attempt_dir / "fixture.json").read_text(encoding="utf-8"))
    traj_path = attempt_dir / "trajectory.json"
    traj = json.loads(traj_path.read_text(encoding="utf-8")) if traj_path.exists() else None

    profile = manifest.get("profile", {})
    cfg = manifest.get("config", {})
    max_steps = int(cfg.get("max_steps", 16))
    timeout_s = float(cfg.get("timeout", 600))
    agent_info = result.get("agent", {})
    elapsed_s = float(agent_info.get("seconds", 0.0))

    messages = traj.get("messages", []) if traj else []
    actions = traj.get("actions", []) if traj else []
    observation_ids = [
        str(m.get("tool_call_id"))
        for m in messages
        if isinstance(m, dict) and m.get("role") == "tool" and m.get("tool_call_id")
    ]
    used_assistant_turns = sum(
        1 for m in messages if isinstance(m, dict) and m.get("role") == "assistant"
    )

    evaluable = bool(result.get("evaluable", False))
    eligible = evaluable and split != "holdout_sealed" and traj is not None
    reason = (
        "holdout_sealed_never_train"
        if split == "holdout_sealed"
        else ("eligible_evaluable_trace" if eligible else f"ineligible:{result.get('status')}")
    )

    rec = ExperienceRecord(
        schema=EXPERIENCE_SCHEMA,
        experiment_id=experiment_id,
        run_id=str(result.get("run") or f"{result['task']}-r{int(result['repeat']):03d}"),
        task_id=str(result["task"]),
        family=str(result["family"]),
        attempt=int(result["repeat"]),
        source_commit=source_commit,
        protocol_version=str(manifest.get("protocol", "MALA-01 v0.1.0")),
        model_id=str(result["model"]),
        model_digest=str(profile.get("checkpoint", "unknown")),
        tokenizer_digest="unavailable_from_cli",
        chat_template_digest=str(profile.get("chat_template", "unknown")),
        generation_settings=dict(profile.get("inference_parameters", {})),
        tool_schema_digest="malyutka-cli-allow-files-allow-shell",
        messages=messages,
        token_capture_mode="unavailable_from_cli",
        prompt_token_ids=None,
        sampled_token_ids=None,
        assistant_loss_mask=None,
        observation_ids=observation_ids,
        workspace_snapshot_initial=dict(fixture.get("files", {})),
        workspace_snapshot_final=hash_workspace_tree(attempt_dir / "workspace"),
        budget_initial={"max_steps": max_steps, "wall_seconds": timeout_s, "output_token_cap": None},
        budget_remaining={
            "steps_remaining_estimate": max(0, max_steps - used_assistant_turns),
            "wall_seconds_remaining": max(0.0, timeout_s - elapsed_s),
        },
        terminal_oracle={
            "functional_pass": bool(result.get("functional_pass", False)),
            "operational_pass": bool(result.get("operational_pass", False)),
            "evaluable": evaluable,
            "status": str(result.get("status", "infrastructure_error")),
            "verification": result.get("verification"),
        },
        journal_link={
            "trajectory_sha256": sha256_bytes(traj_path.read_bytes()) if traj_path.exists() else None,
            "run": result.get("run"),
            "session_status": result.get("session_status"),
            "stats": result.get("trajectory"),
            "action_count": len(actions),
        },
        eligibility={
            "split": split,
            "eligible_for_training": eligible,
            "reason": reason,
        },
        privacy_flags={
            "local_only": bool(profile.get("local_no_forwarding", False)),
            "secrets_redacted": True,
            "external_teacher_allowed": False,
        },
    )
    validate_experience_record(rec)
    return rec


def append_experience_jsonl(path: Path, record: ExperienceRecord) -> None:
    """Append one validated experience/1 record to an append-only JSONL sidecar.

    Refuses symlinks; creates with 0600 permissions when new.
    """
    validate_experience_record(record)
    if path.is_symlink():
        raise ValueError(f"refusing to append to symlink: {path}")
    path.parent.mkdir(parents=True, exist_ok=True)
    line = (json.dumps(record.to_dict(), sort_keys=True, allow_nan=False) + "\n").encode("utf-8")
    flags = os.O_WRONLY | os.O_CREAT | os.O_APPEND | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(str(path), flags, 0o600)
    try:
        os.write(fd, line)
        os.fsync(fd)
    finally:
        os.close(fd)


def read_experience_jsonl(path: Path) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    for raw in path.read_text(encoding="utf-8").splitlines():
        if not raw.strip():
            continue
        rec = json.loads(raw)
        validate_experience_record(rec)
        records.append(rec)
    return records
