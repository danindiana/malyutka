"""M3 trajectory-to-training bridge: append-only experience/1 sidecar and replay."""
from .schema import (
    EXPERIENCE_SCHEMA,
    PRIVILEGED_FEEDBACK_SCHEMA,
    ExperienceRecord,
    PrivilegedFeedbackRecord,
    validate_experience_record,
    validate_privileged_chronology,
    assert_no_privileged_leakage,
    build_assistant_loss_mask,
    verify_token_prefix_roundtrip,
)
from .ingest import (
    hash_workspace_tree,
    ingest_mala01_attempt,
    append_experience_jsonl,
    read_experience_jsonl,
)
from .replay import (
    WorkspaceSnapshot,
    ReplayState,
    capture_workspace_snapshot,
    restore_workspace_snapshot,
    fork_replay_state,
)

__all__ = [
    "EXPERIENCE_SCHEMA",
    "PRIVILEGED_FEEDBACK_SCHEMA",
    "ExperienceRecord",
    "PrivilegedFeedbackRecord",
    "validate_experience_record",
    "validate_privileged_chronology",
    "assert_no_privileged_leakage",
    "build_assistant_loss_mask",
    "verify_token_prefix_roundtrip",
    "hash_workspace_tree",
    "ingest_mala01_attempt",
    "append_experience_jsonl",
    "read_experience_jsonl",
    "WorkspaceSnapshot",
    "ReplayState",
    "capture_workspace_snapshot",
    "restore_workspace_snapshot",
    "fork_replay_state",
]
