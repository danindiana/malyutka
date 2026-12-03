"""Workspace snapshots and counterfactual replay state forking (M3/M6)."""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class WorkspaceSnapshot:
    snapshot_id: str
    files: dict[str, bytes]
    digests: dict[str, str]
    tree_digest: str


@dataclass(frozen=True)
class ReplayState:
    state_id: str
    task_id: str
    turn_index: int
    prefix_messages: tuple[dict[str, Any], ...]
    workspace_snapshot: WorkspaceSnapshot
    model_digest: str
    permissions: tuple[str, ...]
    remaining_steps: int
    remaining_wall_seconds: float
    rng_seed: int | None


def _tree_digest(digests: dict[str, str]) -> str:
    payload = json.dumps(digests, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def capture_workspace_snapshot(workspace_dir: Path) -> WorkspaceSnapshot:
    """Capture an immutable byte-exact snapshot of a workspace; refuse symlinks."""
    root = workspace_dir.resolve()
    files: dict[str, bytes] = {}
    digests: dict[str, str] = {}
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        dirnames.sort()
        filenames.sort()
        cur = Path(dirpath)
        for d in dirnames:
            if (cur / d).is_symlink():
                raise ValueError(f"symlink directory forbidden in snapshot: {cur / d}")
        for name in filenames:
            p = cur / name
            if p.is_symlink():
                raise ValueError(f"symlink file forbidden in snapshot: {p}")
            if not p.is_file():
                continue
            rel = p.relative_to(root).as_posix()
            data = p.read_bytes()
            files[rel] = data
            digests[rel] = hashlib.sha256(data).hexdigest()
    td = _tree_digest(digests)
    return WorkspaceSnapshot(
        snapshot_id=f"ws-{td[:16]}",
        files=files,
        digests=digests,
        tree_digest=td,
    )


def restore_workspace_snapshot(snapshot: WorkspaceSnapshot, target_dir: Path) -> Path:
    """Materialize a snapshot into a brand-new clean directory and verify hashes."""
    if target_dir.exists():
        raise ValueError(f"target replay workspace must not already exist: {target_dir}")
    target_dir.mkdir(parents=True, mode=0o700)
    resolved_root = target_dir.resolve()
    for rel, content in sorted(snapshot.files.items()):
        rel_path = Path(rel)
        if rel_path.is_absolute() or ".." in rel_path.parts:
            raise ValueError(f"unsafe relative path in snapshot: {rel!r}")
        dest = (resolved_root / rel_path).resolve()
        if resolved_root not in dest.parents:
            raise ValueError(f"snapshot path escaped target directory: {rel!r}")
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(content)
        got = hashlib.sha256(dest.read_bytes()).hexdigest()
        if got != snapshot.digests[rel]:
            raise ValueError(f"restored digest mismatch for {rel!r}")
    return resolved_root


def fork_replay_state(
    state: ReplayState,
    branch_dir: Path,
    forced_action: dict[str, Any] | None = None,
) -> tuple[ReplayState, Path]:
    """Fork an identical disposable environment and remaining budget for paired counterfactual trials."""
    if state.remaining_steps < 1 or state.remaining_wall_seconds <= 0:
        raise ValueError("cannot fork state with exhausted remaining budget")
    restored = restore_workspace_snapshot(state.workspace_snapshot, branch_dir)
    prefix = list(state.prefix_messages)
    if forced_action is not None:
        prefix.append({"role": "assistant", "forced_counterfactual_action": forced_action})
    forked = ReplayState(
        state_id=f"{state.state_id}-fork-{hashlib.sha256(str(branch_dir).encode()).hexdigest()[:8]}",
        task_id=state.task_id,
        turn_index=state.turn_index,
        prefix_messages=tuple(prefix),
        workspace_snapshot=state.workspace_snapshot,
        model_digest=state.model_digest,
        permissions=state.permissions,
        remaining_steps=state.remaining_steps,
        remaining_wall_seconds=state.remaining_wall_seconds,
        rng_seed=state.rng_seed,
    )
    return forked, restored
