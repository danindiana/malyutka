"""M4 On-Policy Self-Distillation (OPSD) objective and guards (Zhao et al., ICML 2026)."""
from .objective import (
    OPSDResult,
    FrozenTeacherGuard,
    STYLE_TOKENS,
    MATH_TOKENS,
    log_softmax,
    pointwise_divergence_terms,
    opsd_full_vocab_loss,
    opsd_sampled_token_pg_loss,
    classify_token_category,
    build_opsd_prompts,
)

__all__ = [
    "OPSDResult",
    "FrozenTeacherGuard",
    "STYLE_TOKENS",
    "MATH_TOKENS",
    "log_softmax",
    "pointwise_divergence_terms",
    "opsd_full_vocab_loss",
    "opsd_sampled_token_pg_loss",
    "classify_token_category",
    "build_opsd_prompts",
]
