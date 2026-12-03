"""Declarative allowlisted WSP tensor-edit validator, disposable applier, and controls (M7).

Enforces MODEL-SYLLABUS.md §2 M7:
- Teacher proposals are untrusted declarative data (no executable code/scripts).
- Strictly allowlisted tensor operations (``add``, ``scale``, ``set``), bounded index
  sets, finite values, explicit L2/Linf norm caps, and expected base-checkpoint digest.
- Applied ONLY to disposable research copies; logs every edit receipt and verifies
  bit-exact rollback.
- Generates matched-size/norm random and sham no-op controls.
"""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
import math
import random
from typing import Any

ALLOWED_OPERATIONS = ("add", "scale", "set")
ALLOWED_DTYPES = ("float32", "bfloat16", "float16", "float64")


@dataclass(frozen=True)
class TensorEditProposal:
    proposal_id: str
    tensor_id: str
    shape: tuple[int, ...]
    dtype: str
    operation: str
    indices: tuple[int, ...]
    values: tuple[float, ...]
    max_l2_norm: float
    max_linf_norm: float
    expected_base_digest: str
    hypothesis: str
    proposer_id: str


@dataclass(frozen=True)
class EditReceipt:
    proposal_id: str
    tensor_id: str
    operation: str
    edited_indices: tuple[int, ...]
    original_values: tuple[float, ...]
    new_values: tuple[float, ...]
    delta_l2_norm: float
    delta_linf_norm: float
    base_digest: str
    post_digest: str


def digest_tensor_store(tensors: dict[str, dict[str, Any]]) -> str:
    """Compute a deterministic SHA-256 digest over a flat tensor store."""
    canon = {
        k: {
            "shape": list(v["shape"]),
            "dtype": str(v["dtype"]),
            "data": [repr(float(x)) for x in v["data"]],
        }
        for k, v in sorted(tensors.items())
    }
    raw = json.dumps(canon, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def _prod(shape: tuple[int, ...]) -> int:
    p = 1
    for dim in shape:
        if dim < 1:
            raise ValueError(f"invalid tensor dimension: {dim}")
        p *= dim
    return p


def _compute_new_values(
    current_data: list[float],
    proposal: TensorEditProposal,
) -> tuple[list[float], list[float], float, float]:
    orig: list[float] = []
    new: list[float] = []
    deltas: list[float] = []
    for idx, val in zip(proposal.indices, proposal.values):
        old_v = float(current_data[idx])
        if proposal.operation == "add":
            nv = old_v + val
        elif proposal.operation == "scale":
            nv = old_v * val
        elif proposal.operation == "set":
            nv = val
        else:
            raise ValueError(f"disallowed operation: {proposal.operation!r}")
        if not math.isfinite(nv):
            raise ValueError(f"edit produces non-finite value at index {idx}")
        orig.append(old_v)
        new.append(nv)
        deltas.append(nv - old_v)
    l2 = math.sqrt(sum(d * d for d in deltas))
    linf = max((abs(d) for d in deltas), default=0.0)
    return orig, new, l2, linf


def validate_edit_proposal(
    proposal: TensorEditProposal,
    base_tensors: dict[str, dict[str, Any]],
    base_digest: str,
    max_edited_entries: int = 64,
) -> dict[str, float]:
    """Fail-closed validation of a declarative tensor edit proposal."""
    if proposal.expected_base_digest != base_digest:
        raise ValueError(
            f"base checkpoint digest mismatch: expected {proposal.expected_base_digest}, got {base_digest}"
        )
    if proposal.operation not in ALLOWED_OPERATIONS:
        raise ValueError(f"operation {proposal.operation!r} not in allowlist {ALLOWED_OPERATIONS}")
    if proposal.dtype not in ALLOWED_DTYPES:
        raise ValueError(f"dtype {proposal.dtype!r} not in allowlist {ALLOWED_DTYPES}")
    if proposal.tensor_id not in base_tensors:
        raise ValueError(f"unknown tensor_id: {proposal.tensor_id!r}")
    if not proposal.hypothesis.strip():
        raise ValueError("proposal must include a non-empty hypothesis")
    if proposal.max_l2_norm < 0 or proposal.max_linf_norm < 0:
        raise ValueError("norm bounds must be non-negative")
    if not (math.isfinite(proposal.max_l2_norm) and math.isfinite(proposal.max_linf_norm)):
        raise ValueError("norm bounds must be finite")

    tensor = base_tensors[proposal.tensor_id]
    if tuple(tensor["shape"]) != tuple(proposal.shape):
        raise ValueError(f"shape mismatch: proposal {proposal.shape} != actual {tensor['shape']}")
    if str(tensor["dtype"]) != proposal.dtype:
        raise ValueError(f"dtype mismatch: proposal {proposal.dtype} != actual {tensor['dtype']}")

    total_elems = _prod(tuple(tensor["shape"]))
    if len(tensor["data"]) != total_elems:
        raise ValueError("corrupt tensor store: data length != shape product")
    if len(proposal.indices) != len(proposal.values):
        raise ValueError("indices and values must have identical length")
    if len(proposal.indices) == 0 or len(proposal.indices) > max_edited_entries:
        raise ValueError(f"edited index count must be in [1, {max_edited_entries}]")
    if len(set(proposal.indices)) != len(proposal.indices):
        raise ValueError("duplicate indices in proposal")
    if any(type(i) is not int or i < 0 or i >= total_elems for i in proposal.indices):
        raise ValueError("index out of bounds")
    if any(not math.isfinite(v) for v in proposal.values):
        raise ValueError("non-finite value in proposal")

    _, _, l2, linf = _compute_new_values(tensor["data"], proposal)
    if l2 > proposal.max_l2_norm + 1e-12:
        raise ValueError(f"delta L2 norm {l2:.6g} exceeds limit {proposal.max_l2_norm:.6g}")
    if linf > proposal.max_linf_norm + 1e-12:
        raise ValueError(f"delta Linf norm {linf:.6g} exceeds limit {proposal.max_linf_norm:.6g}")
    return {"delta_l2_norm": l2, "delta_linf_norm": linf}


def apply_edit_to_disposable_copy(
    base_tensors: dict[str, dict[str, Any]],
    proposal: TensorEditProposal,
    max_edited_entries: int = 64,
) -> tuple[dict[str, dict[str, Any]], EditReceipt]:
    """Validate and apply a sparse edit to a disposable copy; never mutate base_tensors."""
    base_digest = digest_tensor_store(base_tensors)
    validate_edit_proposal(proposal, base_tensors, base_digest, max_edited_entries=max_edited_entries)

    copy_store: dict[str, dict[str, Any]] = {
        k: {"shape": tuple(v["shape"]), "dtype": str(v["dtype"]), "data": list(v["data"])}
        for k, v in base_tensors.items()
    }
    target = copy_store[proposal.tensor_id]["data"]
    orig, new, l2, linf = _compute_new_values(target, proposal)
    for idx, nv in zip(proposal.indices, new):
        target[idx] = nv
    post_digest = digest_tensor_store(copy_store)
    receipt = EditReceipt(
        proposal_id=proposal.proposal_id,
        tensor_id=proposal.tensor_id,
        operation=proposal.operation,
        edited_indices=proposal.indices,
        original_values=tuple(orig),
        new_values=tuple(new),
        delta_l2_norm=l2,
        delta_linf_norm=linf,
        base_digest=base_digest,
        post_digest=post_digest,
    )
    return copy_store, receipt


def rollback_edit(
    edited_tensors: dict[str, dict[str, Any]],
    receipt: EditReceipt,
) -> dict[str, dict[str, Any]]:
    """Revert an edit receipt on a copy and verify exact restoration of base_digest."""
    current = digest_tensor_store(edited_tensors)
    if current != receipt.post_digest:
        raise ValueError(f"edited tensor digest mismatch before rollback: {current} != {receipt.post_digest}")
    restored: dict[str, dict[str, Any]] = {
        k: {"shape": tuple(v["shape"]), "dtype": str(v["dtype"]), "data": list(v["data"])}
        for k, v in edited_tensors.items()
    }
    target = restored[receipt.tensor_id]["data"]
    for idx, old_v in zip(receipt.edited_indices, receipt.original_values):
        target[idx] = old_v
    restored_digest = digest_tensor_store(restored)
    if restored_digest != receipt.base_digest:
        raise ValueError(f"rollback failed to restore base digest: {restored_digest} != {receipt.base_digest}")
    return restored


def make_norm_matched_random_control(
    base_tensors: dict[str, dict[str, Any]],
    reference_receipt: EditReceipt,
    seed: int,
) -> TensorEditProposal:
    """Construct a matched-size, matched-L2-norm random sparse edit control (M7)."""
    tensor = base_tensors[reference_receipt.tensor_id]
    n_elems = _prod(tuple(tensor["shape"]))
    k = len(reference_receipt.edited_indices)
    rng = random.Random(seed)
    chosen = tuple(sorted(rng.sample(range(n_elems), k)))
    raw = [rng.gauss(0.0, 1.0) for _ in range(k)]
    raw_norm = math.sqrt(sum(x * x for x in raw)) or 1.0
    scale = reference_receipt.delta_l2_norm / raw_norm
    deltas = tuple(x * scale for x in raw)
    linf = max((abs(x) for x in deltas), default=0.0)
    return TensorEditProposal(
        proposal_id=f"{reference_receipt.proposal_id}-random-ctrl-s{seed}",
        tensor_id=reference_receipt.tensor_id,
        shape=tuple(tensor["shape"]),
        dtype=str(tensor["dtype"]),
        operation="add",
        indices=chosen,
        values=deltas,
        max_l2_norm=reference_receipt.delta_l2_norm + 1e-9,
        max_linf_norm=linf + 1e-9,
        expected_base_digest=reference_receipt.base_digest,
        hypothesis="Matched-size, matched-L2-norm random sparse edit negative control",
        proposer_id="control:random_matched_norm",
    )


def make_sham_noop_control(
    base_tensors: dict[str, dict[str, Any]],
    reference_receipt: EditReceipt,
) -> TensorEditProposal:
    """Construct an exact zero-delta sham edit control (M7)."""
    tensor = base_tensors[reference_receipt.tensor_id]
    k = len(reference_receipt.edited_indices)
    return TensorEditProposal(
        proposal_id=f"{reference_receipt.proposal_id}-sham-noop",
        tensor_id=reference_receipt.tensor_id,
        shape=tuple(tensor["shape"]),
        dtype=str(tensor["dtype"]),
        operation="add",
        indices=reference_receipt.edited_indices,
        values=tuple(0.0 for _ in range(k)),
        max_l2_norm=0.0,
        max_linf_norm=0.0,
        expected_base_digest=reference_receipt.base_digest,
        hypothesis="Zero-delta sham control",
        proposer_id="control:sham_noop",
    )
