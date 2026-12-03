"""M8 narrow deterministic reference operators and gated ablation harness."""
from .reference import (
    ABLATION_MODES,
    OperatorOutcome,
    detect_repeated_actions,
    validate_structured_tool_call,
    verify_bounded_arithmetic,
    GatedOperatorHarness,
)

__all__ = [
    "ABLATION_MODES",
    "OperatorOutcome",
    "detect_repeated_actions",
    "validate_structured_tool_call",
    "verify_bounded_arithmetic",
    "GatedOperatorHarness",
]
