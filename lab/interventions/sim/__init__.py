"""Self-Improvement Memory (SIM) & Continual Recursive Self-Improvement (CRSI).

Implements arXiv:2611.18856v2 ("Self-Improvement Memory Enables Continual
Recursive Self-Improvement") as an external Arm C harness-optimization layer
for Malyutka (SPEC-014), keeping Malyutka's Nim authority kernel untouched.
"""
from __future__ import annotations

from interventions.sim.harness import (
    ExecutionGatingInterlock,
    HarnessConfig,
    apply_harness_patch,
    build_proxy_hooks,
    diff_harnesses,
    make_seed_harness,
    truncate_head_tail,
    validate_harness,
)
from interventions.sim.memory import (
    APPENDIX_D2_GUIDANCE,
    MEMORY_CONDITIONS,
    SIM_SCHEMA,
    SIMAttempt,
    SIMProblem,
    SelfImprovementMemory,
)
from interventions.sim.optimizer import (
    BaseProposer,
    CRSIEngine,
    CandidateEvaluation,
    CandidateProposal,
    ChangeManifest,
    EvalFeedback,
    OllamaLLMProposer,
    RSIRunResult,
    RuleBasedProposer,
    RunHistory,
    SettingInfo,
    TaskOutcome,
    TwoStageSelector,
    assert_evolve_only,
)
from interventions.sim.stats import (
    exact_wilcoxon_signed_rank,
    paired_t_test,
    summarize_paired_continuations,
)

__all__ = [
    "APPENDIX_D2_GUIDANCE",
    "BaseProposer",
    "CRSIEngine",
    "CandidateEvaluation",
    "CandidateProposal",
    "ChangeManifest",
    "EvalFeedback",
    "ExecutionGatingInterlock",
    "HarnessConfig",
    "MEMORY_CONDITIONS",
    "OllamaLLMProposer",
    "RSIRunResult",
    "RuleBasedProposer",
    "RunHistory",
    "SIMAttempt",
    "SIMProblem",
    "SIM_SCHEMA",
    "SelfImprovementMemory",
    "SettingInfo",
    "TaskOutcome",
    "TwoStageSelector",
    "apply_harness_patch",
    "assert_evolve_only",
    "build_proxy_hooks",
    "diff_harnesses",
    "exact_wilcoxon_signed_rank",
    "make_seed_harness",
    "paired_t_test",
    "summarize_paired_continuations",
    "truncate_head_tail",
    "validate_harness",
]
