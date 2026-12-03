"""Exact OPSD full-vocabulary and sampled-token objectives (Zhao et al., ICML 2026, R01).

Implements Equations (6)-(9) and per-token pointwise f-divergence clipping from
``zhao26be.pdf`` pp. 4-5, §3.2 and §4.3.3, plus Appendix C token categories.
Pure Python reference implementation with analytical student-only gradients so
all mathematical invariants can be unit-tested without GPU/PyTorch installed.
"""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
import math
from typing import Sequence

# Exact keyword sets from zhao26be.pdf Appendix C (p. 14).
STYLE_TOKENS: frozenset[str] = frozenset(
    {
        "maybe", "perhaps", "probably", "possibly", "let", "okay", "ok", "alright",
        "hmm", "wait", "because", "since", "so", "thus", "hence", "therefore",
        "but", "however", "although", "though", "yet", "or", "alternatively",
        "instead", "otherwise", "actually", "really", "just", "simply", "basically",
        "very", "quite", "pretty", "rather", "fairly", "now", "then", "next",
        "first", "second", "finally", "try", "see", "check", "note", "recall",
        "think", "idea", "strategy", "approach", "method", "way", "would", "could",
        "should", "might", "can", "huge", "large", "big", "small", "tiny",
        "interesting", "tricky", "complex", "simple",
    }
)

MATH_TOKENS: frozenset[str] = frozenset(
    {
        "exponential", "exponent", "power", "powers", "base", "logarithm",
        "logarithms", "log", "ln", "compare", "comparing", "comparison", "less",
        "equal", "larger", "smaller", "greater", "factor", "factors", "prime",
        "divisible", "equation", "expression", "formula", "inequality", "rational",
        "irrational", "real", "integer", "coefficient", "variable", "constant",
        "sum", "product", "difference", "quotient", "fraction", "denominator",
        "numerator", "root", "square", "cube", "nth", "maximum", "minimum",
        "optimize", "bound",
    }
)


@dataclass(frozen=True)
class OPSDResult:
    loss: float
    eligible_tokens: int
    total_tokens: int
    divergence: str
    clip_tau: float | None
    clipped_entries: int
    per_token_losses: tuple[float, ...]
    student_logit_grads: tuple[tuple[float, ...], ...]
    teacher_grad_norm: float  # Always strictly 0.0 (teacher detached / frozen).


class FrozenTeacherGuard:
    """Verifies that the OPSD teacher policy remains frozen at its initial weights."""

    def __init__(self, initial_weight_digest: str) -> None:
        if not initial_weight_digest.strip():
            raise ValueError("initial_weight_digest must be non-empty")
        self.initial_weight_digest = initial_weight_digest

    @staticmethod
    def digest_parameters(params: dict[str, Sequence[float]]) -> str:
        payload = json.dumps(
            {k: [round(float(x), 12) for x in v] for k, v in sorted(params.items())},
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
        return hashlib.sha256(payload).hexdigest()

    def assert_frozen(self, current_weight_digest: str) -> None:
        if current_weight_digest != self.initial_weight_digest:
            raise ValueError(
                f"OPSD teacher policy drifted from initial weights: "
                f"{current_weight_digest} != {self.initial_weight_digest}"
            )


def log_softmax(logits: Sequence[float]) -> list[float]:
    if not logits:
        raise ValueError("logits must be non-empty")
    if any(not math.isfinite(x) for x in logits):
        raise ValueError("non-finite logit encountered")
    m = max(logits)
    exps = [math.exp(x - m) for x in logits]
    lse = m + math.log(sum(exps))
    return [x - lse for x in logits]


def pointwise_divergence_terms(
    teacher_logits: Sequence[float],
    student_logits: Sequence[float],
    divergence: str = "forward_kl",
    beta: float = 0.5,
) -> tuple[list[float], list[float], list[float]]:
    """Compute per-vocabulary divergence terms l_{n,v} and probs (p_T, p_S).

    - ``forward_kl``: l_v = p_T(v) * (log p_T(v) - log p_S(v)), summing to KL(p_T || p_S)
    - ``reverse_kl``: l_v = p_S(v) * (log p_S(v) - log p_T(v)), summing to KL(p_S || p_T)
    - ``jsd``: generalized JSD_beta(p_T || p_S) = beta*KL(p_T||m) + (1-beta)*KL(p_S||m)
    """
    if len(teacher_logits) != len(student_logits):
        raise ValueError(
            f"vocabulary mismatch: teacher={len(teacher_logits)} vs student={len(student_logits)}"
        )
    log_pt = log_softmax(teacher_logits)
    log_ps = log_softmax(student_logits)
    pt = [math.exp(x) for x in log_pt]
    ps = [math.exp(x) for x in log_ps]

    if divergence == "forward_kl":
        terms = [t * (lt - ls) for t, lt, ls in zip(pt, log_pt, log_ps)]
    elif divergence == "reverse_kl":
        terms = [s * (ls - lt) for s, lt, ls in zip(ps, log_pt, log_ps)]
    elif divergence == "jsd":
        if not (0.0 <= beta <= 1.0):
            raise ValueError("JSD beta must lie in [0, 1]")
        terms = []
        for t, s, lt, ls in zip(pt, ps, log_pt, log_ps):
            m = beta * t + (1.0 - beta) * s
            lm = math.log(max(m, 1e-300))
            terms.append(beta * t * (lt - lm) + (1.0 - beta) * s * (ls - lm))
    else:
        raise ValueError(f"unsupported divergence: {divergence!r}")
    return terms, pt, ps


def _forward_kl_student_grad(
    pt: Sequence[float],
    ps: Sequence[float],
    terms: Sequence[float],
    clip_tau: float | None,
) -> list[float]:
    """Exact analytical gradient d/dz_S of sum_v min(p_T(v)(log p_T(v) - log p_S(v)), tau).

    For active (unclipped) vocabulary entries A = {v : l_v <= tau}:
      d/dz_{S,j} [ sum_{v in A} -p_T(v) log p_S(v) ]
        = (sum_{v in A} p_T(v)) * p_S(j) - I[j in A] * p_T(j).
    When unclipped (A = V), sum_{v in V} p_T(v) = 1, recovering standard (p_S(j) - p_T(j)).
    Teacher logits are treated as strictly constant (zero teacher gradient).
    """
    if clip_tau is None:
        return [s - t for t, s in zip(pt, ps)]
    active = [l <= clip_tau for l in terms]
    active_pt_mass = sum(t for t, a in zip(pt, active) if a)
    return [
        active_pt_mass * s - (t if a else 0.0)
        for t, s, a in zip(pt, ps, active)
    ]


def opsd_full_vocab_loss(
    teacher_logits: Sequence[Sequence[float]],
    student_logits: Sequence[Sequence[float]],
    assistant_mask: Sequence[int],
    divergence: str = "forward_kl",
    clip_tau: float | None = None,
    beta: float = 0.5,
) -> OPSDResult:
    """Compute OPSD full-vocabulary divergence with pointwise clipping (Eq. 6, §3.2).

    - Masks all non-student positions (``assistant_mask[n] == 0``).
    - Normalizes strictly by eligible student token count.
    - Applies pointwise clipping ``min(l_{n,v}, clip_tau)`` per vocabulary entry
      BEFORE summing across vocabulary (never a scalar post-hoc KL cap).
    - Computes exact detached-teacher student logit gradients for ``forward_kl``.
    """
    n_seq = len(student_logits)
    if len(teacher_logits) != n_seq or len(assistant_mask) != n_seq:
        raise ValueError("teacher_logits, student_logits, and assistant_mask must match in length")
    if n_seq == 0:
        raise ValueError("empty sequence")
    if any(m not in (0, 1) for m in assistant_mask):
        raise ValueError("assistant_mask entries must be 0 or 1")
    eligible = sum(assistant_mask)
    if eligible == 0:
        raise ValueError("no eligible student tokens in assistant_mask")

    per_token: list[float] = []
    grads: list[tuple[float, ...]] = []
    clipped_entries = 0
    total_loss = 0.0

    for n in range(n_seq):
        vocab = len(student_logits[n])
        if len(teacher_logits[n]) != vocab:
            raise ValueError(f"vocabulary size mismatch at position {n}")
        if assistant_mask[n] == 0:
            per_token.append(0.0)
            grads.append(tuple(0.0 for _ in range(vocab)))
            continue
        terms, pt, ps = pointwise_divergence_terms(
            teacher_logits[n], student_logits[n], divergence=divergence, beta=beta
        )
        if clip_tau is not None:
            clipped_terms = []
            for lv in terms:
                if lv > clip_tau:
                    clipped_entries += 1
                    clipped_terms.append(clip_tau)
                else:
                    clipped_terms.append(lv)
            tok_loss = sum(clipped_terms)
        else:
            tok_loss = sum(terms)
        if not math.isfinite(tok_loss):
            raise ValueError(f"non-finite token loss at position {n}")
        per_token.append(tok_loss)
        total_loss += tok_loss

        if divergence == "forward_kl":
            raw_g = _forward_kl_student_grad(pt, ps, terms, clip_tau)
            grads.append(tuple(g / eligible for g in raw_g))
        else:
            grads.append(tuple(0.0 for _ in range(vocab)))

    mean_loss = total_loss / eligible
    return OPSDResult(
        loss=mean_loss,
        eligible_tokens=eligible,
        total_tokens=n_seq,
        divergence=divergence,
        clip_tau=clip_tau,
        clipped_entries=clipped_entries,
        per_token_losses=tuple(per_token),
        student_logit_grads=tuple(grads),
        teacher_grad_norm=0.0,
    )


def opsd_sampled_token_pg_loss(
    teacher_logits: Sequence[Sequence[float]],
    student_logits: Sequence[Sequence[float]],
    sampled_token_ids: Sequence[int],
    assistant_mask: Sequence[int],
) -> dict[str, object]:
    """Compute OPSD alternative sampled-token policy-gradient loss (Eq. 9).

    A_n = stop_grad(log p_T(y_n) - log p_S(y_n))
    L = -(1 / |eligible|) * sum_{n: mask_n=1} A_n * log p_S(y_n)
    """
    n_seq = len(student_logits)
    if not (len(teacher_logits) == len(sampled_token_ids) == len(assistant_mask) == n_seq):
        raise ValueError("sequence length mismatch")
    eligible = sum(1 for m in assistant_mask if m == 1)
    if eligible == 0:
        raise ValueError("no eligible tokens")

    total = 0.0
    advantages: list[float] = []
    for n in range(n_seq):
        if assistant_mask[n] == 0:
            advantages.append(0.0)
            continue
        tok = sampled_token_ids[n]
        log_pt = log_softmax(teacher_logits[n])
        log_ps = log_softmax(student_logits[n])
        if tok < 0 or tok >= len(log_ps):
            raise ValueError(f"sampled token id {tok} out of vocab range")
        adv = log_pt[tok] - log_ps[tok]  # detached constant w.r.t. student theta
        advantages.append(adv)
        total += -adv * log_ps[tok]
    return {
        "loss": total / eligible,
        "eligible_tokens": eligible,
        "advantages": advantages,
        "teacher_grad_norm": 0.0,
    }


def classify_token_category(token_text: str) -> str:
    """Classify a token into 'style', 'math', or 'other' per zhao26be.pdf Appendix C."""
    cleaned = token_text.strip().lower().strip(".,;:!?()[]{}\"'`")
    if not cleaned:
        return "other"
    if cleaned in STYLE_TOKENS:
        return "style"
    if cleaned in MATH_TOKENS or any(ch.isdigit() for ch in cleaned) or cleaned in {"+", "-", "*", "/", "=", "<", ">", "<=", ">=", "^"}:
        return "math"
    return "other"


def build_opsd_prompts(problem: str, reference_solution: str) -> dict[str, str]:
    """Build matched student (x) and privileged teacher (x, y*) prompts per Figure 2."""
    if not problem.strip() or not reference_solution.strip():
        raise ValueError("problem and reference_solution must be non-empty")
    student_prompt = f"Problem:\n{problem}\n\nAnswer:"
    teacher_prompt = (
        f"Problem:\n{problem}\n\n"
        f"Here is a reference solution:\n{reference_solution}\n\n"
        "After understanding the reference solution, please try to solve this problem "
        "using your own approach below:\nAnswer:"
    )
    if reference_solution in student_prompt:
        raise ValueError("privileged reference solution leaked into student prompt")
    return {"student_prompt": student_prompt, "teacher_prompt": teacher_prompt}
