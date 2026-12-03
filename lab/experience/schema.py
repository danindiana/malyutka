"""Append-only experience/1 sidecar schema and privileged-feedback chronology guards.

Additive alongside Malyutka's frozen ``trajectory/1`` schema; never replaces it.
Distinguishes exact backend token capture from estimated transcript tokens, and
stores future/privileged feedback separately with explicit availability timestamps.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
import json
from typing import Any, Callable

EXPERIENCE_SCHEMA = "experience/1"
PRIVILEGED_FEEDBACK_SCHEMA = "privileged-feedback/1"
VALID_SPLITS = ("train", "dev", "holdout_sealed")
VALID_TOKEN_MODES = ("exact_backend", "unavailable_from_cli")
VALID_FEEDBACK_KINDS = (
    "reference_solution",
    "compiler_output",
    "test_oracle",
    "retrospective_hindsight",
)


@dataclass(frozen=True)
class ExperienceRecord:
    schema: str
    experiment_id: str
    run_id: str
    task_id: str
    family: str
    attempt: int
    source_commit: str
    protocol_version: str
    model_id: str
    model_digest: str
    tokenizer_digest: str
    chat_template_digest: str
    generation_settings: dict[str, Any]
    tool_schema_digest: str
    messages: list[dict[str, Any]]
    token_capture_mode: str
    prompt_token_ids: list[int] | None
    sampled_token_ids: list[int] | None
    assistant_loss_mask: list[int] | None
    observation_ids: list[str]
    workspace_snapshot_initial: dict[str, str]
    workspace_snapshot_final: dict[str, str]
    budget_initial: dict[str, Any]
    budget_remaining: dict[str, Any]
    terminal_oracle: dict[str, Any]
    journal_link: dict[str, Any]
    eligibility: dict[str, Any]
    privacy_flags: dict[str, bool]

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class PrivilegedFeedbackRecord:
    schema: str
    experiment_id: str
    run_id: str
    task_id: str
    target_turn_index: int
    available_at_step: int
    available_at_utc: str
    feedback_kind: str
    content: str
    source_oracle_digest: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def build_assistant_loss_mask(
    segment_roles: list[tuple[str, int]],
) -> list[int]:
    """Build a per-token binary loss mask: 1 ONLY on student assistant tokens.

    Parameters
    ----------
    segment_roles:
        Ordered list of ``(role, token_count)`` pairs covering the full sequence.
        Only ``role == "assistant"`` receives mask 1; system, user, tool,
        observation, and injected feedback segments receive mask 0.
    """
    mask: list[int] = []
    for role, count in segment_roles:
        if count < 0:
            raise ValueError(f"negative token count for role {role!r}: {count}")
        bit = 1 if role == "assistant" else 0
        mask.extend([bit] * count)
    return mask


def verify_token_prefix_roundtrip(
    prompt_token_ids: list[int],
    sampled_token_ids: list[int],
    assistant_loss_mask: list[int],
    decode_fn: Callable[[list[int]], str] | None = None,
    encode_fn: Callable[[str], list[int]] | None = None,
) -> dict[str, Any]:
    """Verify exact prefix/token alignment and loss-mask invariants (M3 gate).

    Ensures:
    - All token IDs are non-negative integers.
    - ``assistant_loss_mask`` matches total length ``len(prompt) + len(sampled)``.
    - All prompt positions have mask 0 (never backprop through system/user/tool prompts).
    - Every mask entry is strictly 0 or 1.
    - When ``decode_fn`` and ``encode_fn`` are provided, checks whether re-encoding
      decoded text matches exact token IDs and reports any tokenizer drift explicitly.
    """
    if any(type(t) is not int or t < 0 for t in prompt_token_ids):
        raise ValueError("prompt_token_ids must contain non-negative ints")
    if any(type(t) is not int or t < 0 for t in sampled_token_ids):
        raise ValueError("sampled_token_ids must contain non-negative ints")
    full_ids = prompt_token_ids + sampled_token_ids
    if len(assistant_loss_mask) != len(full_ids):
        raise ValueError(
            f"loss mask length {len(assistant_loss_mask)} != total tokens {len(full_ids)}"
        )
    if any(m not in (0, 1) for m in assistant_loss_mask):
        raise ValueError("assistant_loss_mask entries must be 0 or 1")
    if any(m != 0 for m in assistant_loss_mask[: len(prompt_token_ids)]):
        raise ValueError("prompt positions must have loss mask 0")

    reencode_exact: bool | None = None
    if decode_fn is not None and encode_fn is not None:
        text = decode_fn(full_ids)
        reencoded = encode_fn(text)
        reencode_exact = reencoded == full_ids

    return {
        "prompt_tokens": len(prompt_token_ids),
        "sampled_tokens": len(sampled_token_ids),
        "eligible_loss_tokens": sum(assistant_loss_mask),
        "prefix_mask_clean": True,
        "reencode_exact": reencode_exact,
    }


def validate_experience_record(rec: ExperienceRecord | dict[str, Any]) -> None:
    """Validate an experience/1 record against M3 schema and safety constraints."""
    d = rec.to_dict() if isinstance(rec, ExperienceRecord) else rec
    if d.get("schema") != EXPERIENCE_SCHEMA:
        raise ValueError(f"invalid schema: {d.get('schema')!r}")
    for key in ("experiment_id", "run_id", "task_id", "family", "source_commit", "model_id"):
        if not isinstance(d.get(key), str) or not d[key].strip():
            raise ValueError(f"missing or empty required string field: {key}")
    if type(d.get("attempt")) is not int or d["attempt"] < 0:
        raise ValueError("attempt must be a non-negative int")
    mode = d.get("token_capture_mode")
    if mode not in VALID_TOKEN_MODES:
        raise ValueError(f"invalid token_capture_mode: {mode!r}")
    if mode == "exact_backend":
        if d.get("prompt_token_ids") is None or d.get("sampled_token_ids") is None or d.get("assistant_loss_mask") is None:
            raise ValueError("exact_backend mode requires prompt_token_ids, sampled_token_ids, and assistant_loss_mask")
        verify_token_prefix_roundtrip(
            d["prompt_token_ids"], d["sampled_token_ids"], d["assistant_loss_mask"]
        )
    else:
        if d.get("sampled_token_ids") is not None:
            raise ValueError("unavailable_from_cli mode must not fabricate sampled_token_ids")

    elig = d.get("eligibility")
    if not isinstance(elig, dict) or elig.get("split") not in VALID_SPLITS:
        raise ValueError("eligibility.split must be one of train/dev/holdout_sealed")
    if elig["split"] == "holdout_sealed" and elig.get("eligible_for_training"):
        raise ValueError("holdout_sealed records can NEVER be marked eligible_for_training")

    priv = d.get("privacy_flags")
    if not isinstance(priv, dict):
        raise ValueError("privacy_flags must be a dict")
    for flag in ("local_only", "secrets_redacted", "external_teacher_allowed"):
        if type(priv.get(flag)) is not bool:
            raise ValueError(f"privacy_flags.{flag} must be bool")


def validate_privileged_chronology(
    feedback: PrivilegedFeedbackRecord,
    total_turns: int,
) -> None:
    """Validate that privileged feedback obeys causal chronology metadata.

    Privileged feedback is allowed for *offline* hindsight distillation targeting
    an earlier turn only when its ``available_at_step`` is explicitly recorded as
    strictly >= ``target_turn_index`` (never retroactively stamped as available
    before the event occurred).
    """
    if feedback.schema != PRIVILEGED_FEEDBACK_SCHEMA:
        raise ValueError(f"invalid feedback schema: {feedback.schema!r}")
    if feedback.feedback_kind not in VALID_FEEDBACK_KINDS:
        raise ValueError(f"unknown feedback_kind: {feedback.feedback_kind!r}")
    if feedback.target_turn_index < 0 or feedback.target_turn_index >= total_turns:
        raise ValueError(
            f"target_turn_index {feedback.target_turn_index} out of bounds for {total_turns} turns"
        )
    if feedback.available_at_step < feedback.target_turn_index:
        raise ValueError(
            f"chronology violation: available_at_step ({feedback.available_at_step}) "
            f"< target_turn_index ({feedback.target_turn_index})"
        )
    if not feedback.available_at_utc.strip():
        raise ValueError("available_at_utc must be non-empty")


def assert_no_privileged_leakage(
    record: ExperienceRecord,
    feedbacks: list[PrivilegedFeedbackRecord],
    forbidden_markers: list[str] | None = None,
) -> None:
    """Fail closed if any privileged feedback or hidden oracle string appears in inference messages."""
    serialized = json.dumps(record.messages, sort_keys=True)
    for fb in feedbacks:
        if fb.content and fb.content in serialized:
            raise ValueError(
                f"privileged feedback ({fb.feedback_kind}) leaked into student inference messages"
            )
    for marker in forbidden_markers or []:
        if marker and marker in serialized:
            raise ValueError(f"forbidden oracle marker leaked into student messages: {marker!r}")
