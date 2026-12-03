"""M11 immutable operator-only candidate artifact registry and promotion gate."""
from .store import (
    CandidateManifest,
    PromotionDecision,
    CandidateRegistry,
    assert_registry_disjoint_from_workspace,
    evaluate_promotion_gate,
)

__all__ = [
    "CandidateManifest",
    "PromotionDecision",
    "CandidateRegistry",
    "assert_registry_disjoint_from_workspace",
    "evaluate_promotion_gate",
]
