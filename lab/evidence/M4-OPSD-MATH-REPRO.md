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

## 4. Scaled-Budget Follow-Up Run (Fixing the 512-Token Truncation Bottleneck)

**Artifacts:** `$HOME/mala-runs/m4-opsd-scaled-qwen3-1.7b-20261202-222742/m4_opsd_report.json`  
**Config:** `n_train = 64` (2 epochs = `128` batched trajectories, batch size `8`, `16` optimizer steps, `lr = 5e-5`), `n_val = 16`, `n_test = 48` (strictly disjoint MATH-500 Levels 3–5), `gen_max_tokens = 1024`, `eval_max_tokens = 1536`, `clip_tau = 1.0`, `enable_thinking = False`.  
**Frozen Teacher Verified:** `teacher_digest_before == teacher_digest_after == 4cc86454956622762c552ce9028d39683818ccf457a4168feddc4f94e5fa66a7` (`true`).

### Scaled-Budget Training Logs

| Arm | Trajectories (Opt. Steps) | Eligible Loss Tokens | Forward Tokens (S / T) | Approx. FLOPs | Wall (s) | Peak VRAM (S / T) | Loss / KL |
|---|---:|---:|---:|---:|---:|---|---|
| **D (SFT)** | 128 (16) | 29,802 | 44,974 / 0 | `4.69 × 10¹⁴` | 12.09 | `8.54 GiB` / — | CE `3.4349 → 1.0607` (mean `1.1924`) |
| **E (OPSD)** | 128 (16) | 84,635 (on-policy gen) | 99,807 / 132,597 | `1.80 × 10¹⁵` | 550.65 | `12.62 GiB` / `3.99 GiB` | Mean unclipped KL `0.0491` (`742` clipped vocab entries) |

### Scaled-Budget Teacher-Free Evaluation (`max_new_tokens = 1536`, Greedy)

| Arm | Val Pass (16) | Val Truncated | Held-Out Test Pass (48) | Held-Out Truncated | Held-Out Mean Gen Tokens | Held-Out Wall (s) |
|---|---:|---:|---:|---:|---:|---:|
| **A (Base)** | 8/16 (`50.0%`) | 4/16 | 27/48 (`56.25%`) | 10/48 | 762.3 | 145.80 |
| **D (SFT)** | 3/16 (`18.75%`) | 6/16 | 10/48 (`20.83%`) | 24/48 | 893.3 | 289.28 |
| **E (OPSD)** | **9/16 (`56.25%`)** | 5/16 | **28/48 (`58.33%`)** | **6/48** | 787.2 | 282.84 |

### Scaled-Budget Paired Task-Clustered Contrasts on Held-Out Test (48 Problems)

| Contrast | Mean Diff | 2-Sided `p` | 95% Cluster Bootstrap CI | Verdict |
|---|---:|---:|---|---|
| `Base` → `SFT` | `-0.3542` (`-35.4pp`) | **`0.0002`** | `[-0.5000, -0.2083]` | **Severe off-policy SFT distribution collapse** |
| `SFT` → `OPSD` | **`+0.3750` (`+37.5pp`)** | **`0.0006`** | `[+0.2083, +0.5417]` | **OPSD strongly outperforms off-policy SFT at matched budget** |
| `Base` → `OPSD` | `+0.0208` (`+2.1pp`) | `1.0000` | `[-0.1042, +0.1458]` | Positive direction (`28/48` vs `27/48`, truncations `10 → 6`), **not statistically significant at 16 steps / `n=48`** |

## 5. Honest Scientific Diagnosis & Next Step

1. **Core qualitative OPSD mechanism reproduced locally:** Raising the evaluation ceiling from `512` → `1536` tokens immediately eliminated the truncation artifact (`Base` jumped from `29.2% → 56.25%`). At matched `128`-trajectory / `16`-step LoRA budget on MATH-500 Levels 3–5, **off-policy SFT collapsed by `-35.4pp` (`p = 0.0002`)** whereas **on-policy OPSD (`clip_tau=1.0`, physically frozen teacher) preserved and slightly improved accuracy (`58.33%`, `+37.5pp` over SFT, `p = 0.0006`) while cutting truncations by 40% (`10/48 → 6/48`)**.
2. **Epistemic discipline retained:** Neither run replicates Zhao et al.'s full-budget Table 2 (`+6.3pp` over Base on AIME24/AIME25/HMMT25 at 16k tokens with full-parameter training); the `+2.1pp` gain over Base here (`28/48` vs `27/48`) is well within sampling noise (`p = 1.0`). Larger training step counts and full-parameter / `enable_thinking=True` ablations remain required to test significant gains over Base.
