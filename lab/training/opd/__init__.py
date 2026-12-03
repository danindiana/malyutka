"""M6 larger-teacher OPD alignment validator and counterfactual intervention bridge."""
from .counterfactual import (
    TEACHER_CHANNELS,
    PairedCounterfactualTrial,
    check_opd_vocabulary_alignment,
    estimate_intervention_value,
    assign_randomized_guard_episodes,
)

__all__ = [
    "TEACHER_CHANNELS",
    "PairedCounterfactualTrial",
    "check_opd_vocabulary_alignment",
    "estimate_intervention_value",
    "assign_randomized_guard_episodes",
]
