# M4 Reduced-Budget GPU OPSD Math Reproduction Report

**Date:** 2026-12-02  
**Replication Label:** `reduced_budget_local_reproduction_not_full_table2` (NOT a full-budget replication of Zhao et al. ICML 2026 Table 2 AIME24/AIME25/HMMT25 at 16k tokens)  
**Model:** `Qwen/Qwen3-1.7B` (unquantized `bfloat16`, HF revision `70d244cc86ccca08cf5af4e1e306ecf908b1ad5e`)  
**Dataset:** `HuggingFaceH4/MATH-500` (Levels 3–5, strictly disjoint `24` train / `8` val / `24` untouched held-out test via `assert_split_disjointness`)  
**Hardware:** Student on `cuda:0` (**NVIDIA GeForce RTX 4080 SUPER**, 16 GiB); physically separate frozen initial teacher on `cuda:1` (**NVIDIA GeForce RTX 5070**, 12 GiB); PyTorch `2.11.0+cu128` (`~/mala-venvs/lab-gpu`)  
**Script & Artifacts:** [run_m4_math_repro.py](../training/opsd/run_m4_math_repro.py), [torch_trainer.py](../training/opsd/torch_trainer.py), raw report at `$HOME/mala-runs/m4-opsd-qwen3-1.7b-20261202-221104/m4_opsd_report.json`

## 1. Implementation & Invariant Verification

- **Exact objective (`torch_opsd_forward_kl_loss`):** Chunked full-vocabulary (`V = 151,936`) forward KL $\mathrm{KL}(p_T \| p_S)$ with published per-vocabulary pointwise clipping $\sum_v \min(\ell^{(f)}_{n,v}, \tau)$ (`clip_tau = 1.0`), strict non-student masking, and normalization by actual eligible student token count.
- **Unit-test parity:** `test_torch_opsd_matches_reference_exact_loss_and_grads` verified `1e-5` numerical parity on loss and student logit gradients against the pure-Python reference across `tau in {None, 0.25, 0.05}`, with `teacher_logits.grad is None`.
- **Frozen teacher verification:** Physically separate `bf16` teacher on `cuda:1` (`requires_grad_(False)`, `.eval()`), verified bit-identical before and after training via `FrozenTeacherGuard`:
  - `teacher_digest_before`: `4cc86454956622762c552ce9028d39683818ccf457a4168feddc4f94e5fa66a7`
  - `teacher_digest_after`:  `4cc86454956622762c552ce9028d39683818ccf457a4168feddc4f94e5fa66a7`
  - `teacher_verified_frozen`: `true`
- **No teacher leakage at evaluation:** All `val` and `held_out_test` evaluations used strictly teacher-free student prompts (`enable_thinking=False`, greedy `do_sample=False`, `max_new_tokens=512`), asserting `reference_solution not in student_prompt`.

## 2. Training Cost, Memory & Optimization Logs (LoRA `r=16, alpha=32`, 24 Train Problems × 2 Epochs = 48 Steps, `lr=1e-4`)

| Arm | Steps | Eligible Loss Tokens | Forward Tokens (S / T) | Approx. FLOPs | Wall (s) | Peak VRAM (Student / Teacher) | Loss Trajectory |
|---|---:|---:|---:|---:|---:|---|---|
| **D (SFT)** | 48 | 10,130 | 14,988 / 0 | `1.56 × 10¹⁴` | 5.28 | `7.74 GiB` / — | CE `3.4349 → 0.7968` (mean `0.7834`) |
| **E (OPSD)** | 48 | 17,202 (on-policy gen) | 22,060 / 33,414 | `4.06 × 10¹⁴` | 538.18 | `6.30 GiB` / `3.70 GiB` | Clipped KL `0.0493 → 0.0226` (unclipped `0.0562 → 0.0226`; `147` clipped vocab entries) |

## 3. Evaluation Results (Teacher-Free, Greedy `max_new_tokens=512`, `enable_thinking=False`)

| Arm | Val Pass (8) | Val Truncated | Val Mean Gen Tokens | Held-Out Test Pass (24) | Held-Out Truncated | Held-Out Mean Gen Tokens | Held-Out Wall (s) |
|---|---:|---:|---:|---:|---:|---:|---:|
| **A (Base)** | 1/8 (`12.5%`) | 6/8 | 477.0 | **7/24 (`29.2%`)** | 14/24 | 429.1 | 24.06 |
| **D (SFT)** | 2/8 (`25.0%`) | 1/8 | 157.4 | **5/24 (`20.8%`)** | 2/24 | 134.9 | 36.91 |
| **E (OPSD)** | 2/8 (`25.0%`) | 6/8 | 493.1 | **6/24 (`25.0%`)** | 16/24 | 446.2 | 49.16 |

### Paired Task-Clustered Contrasts on Untouched Held-Out Test (24 Problems, 10,000 Permutation Resamples, 5,000 Cluster Bootstrap Draws)

| Contrast | Mean Diff | 2-Sided `p` | 95% Cluster Bootstrap CI | Verdict |
|---|---:|---:|---|---|
| `Base` → `SFT` | `-0.0833` (`-8.3pp`) | `0.7285` | `[-0.3333, +0.1250]` | Null / mild off-policy regression |
| `Base` → `OPSD` | `-0.0417` (`-4.2pp`) | `1.0000` | `[-0.1667, +0.0833]` | **Null (no gain at reduced 48-step / 512-tok budget)** |
| `SFT` → `OPSD` | `+0.0417` (`+4.2pp`) | `1.0000` | `[-0.2083, +0.2917]` | Null (tighter stability than SFT) |

## 4. Honest Scientific Diagnosis & Next Step

1. **What succeeded:** The dual-GPU exact full-vocab OPSD pipeline (`torch_opsd_forward_kl_loss` + pointwise clipping + physically separate frozen teacher + SHA-256 drift guard + disjoint train/val/test evaluation) executed end-to-end with zero OOMs (`6.30 / 3.70 GiB`), clean forward KL convergence (`0.0562 → 0.0226`), and zero teacher leakage.
2. **Negative / null held-out result (retained):** At this reduced budget (24 train problems, 48 LoRA steps, `enable_thinking=False`, `max_new_tokens=512`), **neither SFT (`5/24`) nor OPSD (`6/24`) outperformed Base (`7/24`) on held-out MATH-500 Levels 3–5**.
3. **Behavioral contrast observed:** Off-policy SFT sharply compressed generation length (`429 → 135` tokens, mimicking terse ground-truth MATH-500 solutions) and dropped `-8.3pp` (`CI [-33.3pp, +12.5pp]`), whereas on-policy OPSD preserved the student's native step-by-step derivation length (`446` tokens) with narrower variance (`CI [-16.7pp, +8.3pp]`).
4. **Primary bottleneck identified:** **`14/24` Base outputs and `16/24` OPSD outputs truncated at the `512`-token eval ceiling** before emitting `\boxed{...}` on MATH-500 Levels 3–5. Any serious M4 reproduction attempt requires (a) larger generation/eval budgets (`≥ 1024–2048` tokens, with `enable_thinking=True` tested separately), (b) larger training sets (`≥ 200–500` problems / batched rollouts via vLLM or batched `generate()`), and (c) full-parameter vs. LoRA ablation before claiming reproduction of Zhao et al. Table 2.
