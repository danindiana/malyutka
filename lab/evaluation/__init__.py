"""M2/M11 evaluation, paired task-level statistics, economics, and holdout sealing."""
from .metrics import (
    classify_failure,
    summarize_attempts,
    empirical_reach,
    accuracy_cost_curve,
)
from .stats import (
    task_level_paired_differences,
    paired_permutation_test,
    cluster_bootstrap_ci,
    noninferiority_check,
)
from .economics import (
    BreakEvenResult,
    break_even_episodes,
    cost_per_verified_success,
    expected_net_utility,
)
from .holdout import (
    HoldoutManifest,
    create_sealed_holdout_manifest,
    verify_holdout_manifest,
    assert_split_disjointness,
)

__all__ = [
    "classify_failure",
    "summarize_attempts",
    "empirical_reach",
    "accuracy_cost_curve",
    "task_level_paired_differences",
    "paired_permutation_test",
    "cluster_bootstrap_ci",
    "noninferiority_check",
    "BreakEvenResult",
    "break_even_episodes",
    "cost_per_verified_success",
    "expected_net_utility",
    "HoldoutManifest",
    "create_sealed_holdout_manifest",
    "verify_holdout_manifest",
    "assert_split_disjointness",
]
