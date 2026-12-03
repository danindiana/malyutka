"""PyTorch GPU implementation of exact OPSD (Zhao et al., ICML 2026, R01).

Implements memory-safe chunked full-vocabulary forward KL with published
per-vocabulary pointwise f-divergence clipping:

    L_n = sum_{v in V} min( p_T(v) * (log p_T(v) - log p_S(v)), tau )

Teacher logits are strictly detached (`torch.no_grad()`) and the teacher model
remains frozen at its initial weights (verified via SHA-256 parameter digest).
"""
from __future__ import annotations

import hashlib
import re
from typing import Any


def _require_torch() -> Any:
    try:
        import torch
        import torch.nn.functional as F
    except ImportError as exc:
        raise RuntimeError(
            "PyTorch is required for lab.training.opsd.torch_trainer "
            "(use the isolated GPU venv, e.g. ~/mala-venvs/lab-gpu/bin/python)"
        ) from exc
    return torch, F


def digest_torch_module(model: Any, max_tensors: int = 16) -> str:
    """Compute a deterministic SHA-256 digest over sampled model parameters."""
    torch, _ = _require_torch()
    h = hashlib.sha256()
    params = list(model.named_parameters())
    if not params:
        raise ValueError("model has no parameters")
    step = max(1, len(params) // max_tensors)
    for name, p in params[::step]:
        h.update(name.encode("utf-8"))
        arr = p.detach().to("cpu", dtype=torch.float32).contiguous().numpy().tobytes()
        h.update(arr)
    return h.hexdigest()


def torch_opsd_forward_kl_loss(
    teacher_logits: Any,
    student_logits: Any,
    assistant_mask: Any,
    clip_tau: float | None = None,
    chunk_size: int = 32,
) -> dict[str, Any]:
    """Compute exact full-vocabulary OPSD forward KL with pointwise clipping.

    Args:
        teacher_logits: Tensor of shape [T, V] (detached; no gradient flows to teacher).
        student_logits: Tensor of shape [T, V] (requires_grad=True for training).
        assistant_mask: 1D tensor of shape [T] with values in {0, 1}.
        clip_tau: Optional pointwise clip threshold tau applied per (n, v) entry
            BEFORE summing over vocabulary (Eq. 6 / §3.2 / §4.3.3).
        chunk_size: Number of eligible tokens processed per vocab-sized chunk so
            [chunk, V] float32 tensors stay bounded in VRAM.

    Returns:
        Dict with differentiable scalar `loss`, integer `eligible_tokens`,
        `clipped_entries`, `mean_unclipped_kl`, and `clip_tau`.
    """
    torch, F = _require_torch()
    if teacher_logits.ndim != 2 or student_logits.ndim != 2:
        raise ValueError("teacher_logits and student_logits must have shape [T, V]")
    if teacher_logits.shape != student_logits.shape:
        raise ValueError(
            f"shape mismatch: teacher={tuple(teacher_logits.shape)} vs student={tuple(student_logits.shape)}"
        )
    if assistant_mask.ndim != 1 or assistant_mask.shape[0] != student_logits.shape[0]:
        raise ValueError("assistant_mask must have shape [T] matching logits")

    mask_bool = assistant_mask.to(device=student_logits.device).bool()
    eligible_idx = torch.nonzero(mask_bool, as_tuple=False).squeeze(-1)
    eligible = int(eligible_idx.numel())
    if eligible == 0:
        raise ValueError("no eligible student tokens in assistant_mask")

    total_loss = student_logits.new_zeros((), dtype=torch.float32)
    total_unclipped = 0.0
    clipped_entries = 0

    for start in range(0, eligible, max(1, int(chunk_size))):
        idx = eligible_idx[start : start + max(1, int(chunk_size))]
        s_chunk = student_logits.index_select(0, idx).to(torch.float32)
        with torch.no_grad():
            t_idx = idx.to(device=teacher_logits.device)
            t_chunk = teacher_logits.index_select(0, t_idx).detach().to(
                device=s_chunk.device, dtype=torch.float32
            )
            log_pt = F.log_softmax(t_chunk, dim=-1)
            pt = torch.exp(log_pt)

        log_ps = F.log_softmax(s_chunk, dim=-1)
        terms = pt * (log_pt - log_ps)  # [chunk, V]
        total_unclipped += float(terms.detach().sum().item())

        if clip_tau is not None:
            tau = float(clip_tau)
            clipped_entries += int((terms.detach() > tau).sum().item())
            terms = torch.clamp(terms, max=tau)

        total_loss = total_loss + terms.sum()

    mean_loss = total_loss / float(eligible)
    if not torch.isfinite(mean_loss):
        raise ValueError("non-finite OPSD loss encountered")

    return {
        "loss": mean_loss,
        "eligible_tokens": eligible,
        "total_tokens": int(student_logits.shape[0]),
        "clipped_entries": clipped_entries,
        "mean_unclipped_kl": total_unclipped / float(eligible),
        "clip_tau": clip_tau,
    }


def extract_boxed_answer(text: str) -> str | None:
    """Extract the final LaTeX \\boxed{...} answer with balanced brace parsing."""
    idx = text.rfind("\\boxed{")
    if idx != -1:
        start = idx + len("\\boxed{")
        depth = 1
        i = start
        while i < len(text) and depth > 0:
            if text[i] == "{":
                depth += 1
            elif text[i] == "}":
                depth -= 1
            i += 1
        if depth == 0:
            return text[start : i - 1].strip()
    # Fallback: final #### <ans> or "Final Answer: <ans>"
    m = re.search(r"####\s*([^\n]+)", text)
    if m:
        return m.group(1).strip()
    return None


def normalize_math_answer(ans: str | None) -> str:
    """Deterministic normalizer for simple numeric/LaTeX math answers."""
    if ans is None:
        return ""
    s = ans.strip()
    s = s.replace("$", "").replace(",", "").replace(" ", "")
    s = s.replace("\\left", "").replace("\\right", "")
    s = s.replace("\\dfrac", "\\frac").replace("\\tfrac", "\\frac")
    s = s.rstrip(".")
    return s


def math_answers_match(pred: str | None, gold: str | None) -> bool:
    np = normalize_math_answer(pred)
    ng = normalize_math_answer(gold)
    if not np or not ng:
        return False
    if np == ng:
        return True
    try:
        return abs(float(np) - float(ng)) < 1e-6
    except ValueError:
        return False
