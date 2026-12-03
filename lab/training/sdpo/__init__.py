"""M5 Self-Distillation Policy Optimization (SDPO) & multi-turn hindsight (A01-A04)."""
from .hindsight import (
    FEEDBACK_ARMS,
    TurnHindsightSample,
    compress_environmental_feedback,
    build_sdpo_turn_sample,
    validate_sdpo_batch,
)

__all__ = [
    "FEEDBACK_ARMS",
    "TurnHindsightSample",
    "compress_environmental_feedback",
    "build_sdpo_turn_sample",
    "validate_sdpo_batch",
]
