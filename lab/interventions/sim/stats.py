"""Paired statistical analysis for CRSI continuation studies (Appendix C.4).

Implements pure-stdlib exact paired t-test, exact Student-t confidence intervals,
exact two-sided Wilcoxon signed-rank test (average ranks for ties + exact 2^n
sign enumeration, matching arXiv:2611.18856v2 Appendix C.4), and Cohen's d_z.
"""
from __future__ import annotations

import itertools
import math
import random
from typing import Any


def _betacf(a: float, b: float, x: float) -> float:
    """Continued fraction for incomplete beta function (Lentz's method)."""
    max_iter = 200
    eps = 3.0e-12
    fpmin = 1.0e-300
    qab = a + b
    qap = a + 1.0
    qam = a - 1.0
    c = 1.0
    d = 1.0 - qab * x / qap
    if abs(d) < fpmin:
        d = fpmin
    d = 1.0 / d
    h = d
    for m in range(1, max_iter + 1):
        m2 = 2 * m
        aa = m * (b - m) * x / ((qam + m2) * (a + m2))
        d = 1.0 + aa * d
        if abs(d) < fpmin:
            d = fpmin
        c = 1.0 + aa / c
        if abs(c) < fpmin:
            c = fpmin
        d = 1.0 / d
        h *= d * c

        aa = -(a + m) * (qab + m) * x / ((a + m2) * (qap + m2))
        d = 1.0 + aa * d
        if abs(d) < fpmin:
            d = fpmin
        c = 1.0 + aa / c
        if abs(c) < fpmin:
            c = fpmin
        d = 1.0 / d
        delta = d * c
        h *= delta
        if abs(delta - 1.0) < eps:
            break
    return h


def _regularized_incomplete_beta(a: float, b: float, x: float) -> float:
    if x <= 0.0:
        return 0.0
    if x >= 1.0:
        return 1.0
    bt = math.exp(
        math.lgamma(a + b) - math.lgamma(a) - math.lgamma(b) + a * math.log(x) + b * math.log(1.0 - x)
    )
    if x < (a + 1.0) / (a + b + 2.0):
        return bt * _betacf(a, b, x) / a
    return 1.0 - bt * _betacf(b, a, 1.0 - x) / b


def student_t_two_sided_p(t_stat: float, df: int) -> float:
    """Exact two-sided p-value for Student's t distribution with df >= 1."""
    if df < 1:
        raise ValueError("df must be >= 1")
    if math.isinf(t_stat):
        return 0.0
    if t_stat == 0.0:
        return 1.0
    x = df / (df + t_stat * t_stat)
    return max(0.0, min(1.0, _regularized_incomplete_beta(0.5 * df, 0.5, x)))


def student_t_critical(df: int, alpha: float = 0.05) -> float:
    """Exact two-sided critical value t_{alpha/2, df} via bisection."""
    if df < 1 or not (0.0 < alpha < 1.0):
        raise ValueError("require df >= 1 and 0 < alpha < 1")
    lo, hi = 0.0, 1.0
    while student_t_two_sided_p(hi, df) > alpha:
        hi *= 2.0
    for _ in range(80):
        mid = 0.5 * (lo + hi)
        if student_t_two_sided_p(mid, df) > alpha:
            lo = mid
        else:
            hi = mid
    return 0.5 * (lo + hi)


def paired_t_test(
    baseline_scores: list[float],
    candidate_scores: list[float],
    alpha: float = 0.05,
) -> dict[str, Any]:
    """Two-sided paired t-test, (1-alpha) t-CI, and Cohen's d_z."""
    if len(baseline_scores) != len(candidate_scores):
        raise ValueError("paired arrays must have identical length")
    n = len(baseline_scores)
    if n < 2:
        raise ValueError("paired t-test requires at least 2 pairs")
    diffs = [float(c) - float(b) for b, c in zip(baseline_scores, candidate_scores)]
    mean_d = sum(diffs) / n
    var_d = sum((d - mean_d) ** 2 for d in diffs) / (n - 1)
    sd_d = math.sqrt(var_d)
    se_d = sd_d / math.sqrt(n)
    df = n - 1
    if sd_d == 0.0:
        t_stat = 0.0 if mean_d == 0.0 else math.copysign(math.inf, mean_d)
        p_val = 1.0 if mean_d == 0.0 else 0.0
        dz = 0.0 if mean_d == 0.0 else math.copysign(math.inf, mean_d)
        ci_low = mean_d
        ci_high = mean_d
    else:
        t_stat = mean_d / se_d
        p_val = student_t_two_sided_p(t_stat, df)
        dz = mean_d / sd_d
        t_crit = student_t_critical(df, alpha=alpha)
        ci_low = mean_d - t_crit * se_d
        ci_high = mean_d + t_crit * se_d

    return {
        "n": n,
        "df": df,
        "mean_difference": mean_d,
        "sd_difference": sd_d,
        "se_difference": se_d,
        "t_stat": t_stat,
        "p_value_two_sided": p_val,
        "ci_low": ci_low,
        "ci_high": ci_high,
        "alpha": alpha,
        "cohens_dz": dz,
    }


def _average_ranks(abs_values: list[float]) -> list[float]:
    """Assign 1-based average ranks to ties."""
    indexed = sorted(enumerate(abs_values), key=lambda kv: kv[1])
    ranks = [0.0] * len(abs_values)
    i = 0
    while i < len(indexed):
        j = i + 1
        while j < len(indexed) and abs(indexed[j][1] - indexed[i][1]) <= 1e-12:
            j += 1
        avg_rank = 0.5 * ((i + 1) + j)
        for k in range(i, j):
            ranks[indexed[k][0]] = avg_rank
        i = j
    return ranks


def exact_wilcoxon_signed_rank(
    diffs: list[float],
    exact_threshold: int = 18,
    n_resamples: int = 50000,
    seed: int = 0,
) -> dict[str, Any]:
    """Two-sided Wilcoxon signed-rank test (Appendix C.4: average ranks + 2^n enumeration)."""
    nz = [float(d) for d in diffs if abs(float(d)) > 1e-12]
    n_nz = len(nz)
    if n_nz == 0:
        return {
            "n_nonzero": 0,
            "w_plus": 0.0,
            "w_minus": 0.0,
            "p_value_two_sided": 1.0,
            "mode": "exact",
            "draws": 1,
        }
    ranks = _average_ranks([abs(d) for d in nz])
    total_rank_sum = sum(ranks)
    w_plus = sum(r for d, r in zip(nz, ranks) if d > 0.0)
    w_minus = total_rank_sum - w_plus
    obs_dev = abs(w_plus - 0.5 * total_rank_sum)

    if n_nz <= exact_threshold:
        draws = 1 << n_nz
        extreme = 0
        for bits in itertools.product((0, 1), repeat=n_nz):
            wp = sum(r for b, r in zip(bits, ranks) if b == 1)
            if abs(wp - 0.5 * total_rank_sum) >= obs_dev - 1e-12:
                extreme += 1
        p_val = extreme / draws
        mode = "exact"
    else:
        rng = random.Random(seed)
        draws = n_resamples
        extreme = 0
        for _ in range(n_resamples):
            wp = sum(r for r in ranks if rng.getrandbits(1))
            if abs(wp - 0.5 * total_rank_sum) >= obs_dev - 1e-12:
                extreme += 1
        p_val = (extreme + 1) / (n_resamples + 1)
        mode = "monte_carlo"

    return {
        "n_nonzero": n_nz,
        "w_plus": w_plus,
        "w_minus": w_minus,
        "p_value_two_sided": p_val,
        "mode": mode,
        "draws": draws,
    }


def summarize_paired_continuations(pairs: list[dict[str, Any]]) -> dict[str, Any]:
    """Summarize paired CRSI runs (Table 3 / Appendix C.4 format)."""
    if not pairs:
        raise ValueError("pairs must be non-empty")
    starts = [float(p["start"]) for p in pairs]
    no_sim = [float(p["no_sim"]) for p in pairs]
    with_sim = [float(p["sim"]) for p in pairs]
    diffs = [s - n for n, s in zip(no_sim, with_sim)]

    sim_wins = sum(1 for d in diffs if d > 1e-12)
    no_sim_wins = sum(1 for d in diffs if d < -1e-12)
    ties = len(diffs) - sim_wins - no_sim_wins

    out: dict[str, Any] = {
        "n_pairs": len(pairs),
        "mean_start": sum(starts) / len(starts),
        "mean_no_sim": sum(no_sim) / len(no_sim),
        "mean_sim": sum(with_sim) / len(with_sim),
        "mean_delta": sum(diffs) / len(diffs),
        "sim_wins": sim_wins,
        "no_sim_wins": no_sim_wins,
        "ties": ties,
    }
    if len(pairs) >= 2:
        t_res = paired_t_test(no_sim, with_sim)
        w_res = exact_wilcoxon_signed_rank(diffs)
        out["paired_t"] = t_res
        out["signed_rank"] = w_res
    return out
