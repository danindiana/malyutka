"""M7 Weight-Space Programming (WSP) declarative edit validator, rollback, and controls."""
from .proposal import (
    ALLOWED_OPERATIONS,
    TensorEditProposal,
    EditReceipt,
    digest_tensor_store,
    validate_edit_proposal,
    apply_edit_to_disposable_copy,
    rollback_edit,
    make_norm_matched_random_control,
    make_sham_noop_control,
)

__all__ = [
    "ALLOWED_OPERATIONS",
    "TensorEditProposal",
    "EditReceipt",
    "digest_tensor_store",
    "validate_edit_proposal",
    "apply_edit_to_disposable_copy",
    "rollback_edit",
    "make_norm_matched_random_control",
    "make_sham_noop_control",
]
