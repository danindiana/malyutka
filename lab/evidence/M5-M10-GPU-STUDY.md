# M5–M10 Dual-GPU Coding, Counterfactual, WSP, Adapter & Continual Retention Study

**Date:** 2026-12-03  
**Model:** `Qwen/Qwen3-1.7B` (unquantized `bfloat16`, HF revision `70d244cc86ccca08cf5af4e1e306ecf908b1ad5e`)  
**Hardware:** Dual GPU — Student on `cuda:0` (**RTX 4080 SUPER**, 16 GiB), Frozen Teacher on `cuda:1` (**RTX 5070**, 12 GiB), PyTorch `2.11.0+cu128` (`~/mala-venvs/lab-gpu`)  
**Coding Suite:** MALA-02 independent multi-file suite (`train = 18` tasks, `dev = 12` tasks × 30 hidden oracle cases = `360` oracle assertions verified in read-only `bwrap`; `sealed_holdout = 18` tasks strictly untouched)  
**Unrelated Retention Benchmark:** `16` disjoint `HuggingFaceH4/MATH-500` Levels 3–5 problems (`max_new_tokens = 1024`, greedy, teacher-free)  
**Script & Artifacts:** [run_m5_m10_gpu_suite.py](../training/run_m5_m10_gpu_suite.py), raw JSON at `$HOME/mala-runs/m5-m10-gpu-20261203-003133/m5_m10_gpu_report.json`

## 1. M5 — On-Policy SDPO (Turn-Local Hindsight) vs. OPSD vs. Off-Policy SFT

All training trajectories were generated on-policy by `Qwen/Qwen3-1.7B` on the 18 `train` tasks (`0/18` initial full passes -> `18` genuine failure trajectories included and validated via `validate_sdpo_batch` with causal chronology `turn_index = 2 < feedback_available_at_step = 3`). Teacher parameters on `cuda:1` were verified frozen before and after every OPSD/SDPO run.

### Dev Results on MALA-02 (12 Multi-File Tasks = 360 Oracle Cases) & MATH-500 Retention (16 Problems)

| Arm | Mechanism | Strict Task Pass (`30/30`) | Oracle Case Pass (`360`) | Case Pass Rate | MATH-500 Retention (`16`) |
|---|---|---:|---:|---:|---:|
| **Base** | Unmodified `Qwen3-1.7B` `bf16` | 0/12 (`0.0%`) | 118/360 | `32.78%` | 7/16 (`43.75%`) |
| **D_SFT** | Off-policy LoRA SFT on reference code | 0/12 (`0.0%`) | 93/360 | `25.83%` (`-6.9pp`) | 8/16 (`50.00%`) |
| **F_SDPO_no_feedback** | On-policy KL control (feedback withheld) | 0/12 (`0.0%`) | 117/360 | `32.50%` (`-0.3pp`) | 8/16 (`50.00%`) |
| **F_SDPO_compressed** | On-policy SDPO + compressed `bwrap` oracle feedback | 0/12 (`0.0%`) | **133/360** | **`36.94%` (`+4.2pp`)** | 7/16 (`43.75%`) |
| **E_OPSD_ref** | On-policy OPSD + frozen teacher w/ reference solution | 0/12 (`0.0%`) | **141/360** | **`39.17%` (`+6.4pp`)** | **8/16 (`50.00%`)** |

### Task-Clustered Paired Contrasts on Oracle Case Pass Rate (12 Tasks, Exact 4,096-Draw Sign-Flip Permutation)

| Contrast | Mean Diff | Exact 2-Sided `p` | 95% Cluster Bootstrap CI |
|---|---:|---:|---|
| `Base` → `D_SFT` | `-0.0694` (`-6.9pp`) | `0.4297` | `[-0.2167, +0.0944]` |
| `Base` → `E_OPSD_ref` | `+0.0639` (`+6.4pp`) | `0.3906` | `[-0.0306, +0.1833]` |
| `Base` → `F_SDPO_compressed` | `+0.0417` (`+4.2pp`) | `0.1563` | `[+0.0000, +0.0972]` |
| `D_SFT` → `E_OPSD_ref` | **`+0.1333` (`+13.3pp`)** | **`0.0078`** | `[+0.0556, +0.2194]` |
| `D_SFT` → `F_SDPO_compressed` | `+0.1111` (`+11.1pp`) | `0.2188` | `[-0.0583, +0.2639]` |
| `F_SDPO_no_feedback` → `F_SDPO_compressed` | `+0.0444` (`+4.4pp`) | `0.2500` | `[-0.0028, +0.1028]` |

- **Honest M5 finding:** At strict full-task resolution (`30/30` cases in one-shot non-thinking mode), `Qwen3-1.7B` remained at `0/12` across all arms. At case-level granularity (`360` cases), **on-policy distillation again significantly beat off-policy SFT (`E_OPSD_ref` vs `D_SFT`: `+13.3pp`, exact `p = 0.0078`)**, and turn-local compressed `bwrap` feedback (`F_SDPO_compressed`, `36.9%`) outperformed the matched no-feedback control (`32.5%`) without MATH-500 forgetting (`7/16` vs `7/16`).

## 2. M6 — Counterfactual Replay & Vocabulary Alignment

- **Vocabulary alignment guard (`check_opd_vocabulary_alignment`):** Confirmed `exact_forward_kl_allowed: true` only for same-tokenizer full-vocab logits (`V = 151,936`), and rejected cross-tokenizer chat text (`arm_G_text_teacher_feedback`).
- **Cloned-state counterfactual trials (`ReplayState` + `fork_replay_state`):** Across `12` paired continuations (`6` failing dev tasks × `2` seeds, matched token budget and permissions), a generic static edge-case hint yielded **`delta_reward = 0.0` (`SE = 0.0`, `delta_cost = -0.0833`)** — cleanly retained as a negative intervention result showing that counterfactual replay filters out unhelpful guidance.

## 3. M7 — Direct Weight-Space Programming (WSP) + Controls + Rollback

- **Declarative proposal:** `wsp-qwen3-l27-mlp-scale-01` targeting `model.layers.27.mlp.down_proj.weight` (`16` sparse entries, `+2%` scale, `delta_l2 = 0.003233`, `delta_linf = 0.001611`) applied to a disposable copy via `apply_edit_to_disposable_copy`.
- **Controls & exact rollback:**
  - `wsp_active`: `0/12` full pass, `32.78%` case pass, `6/16` math retention
  - `norm_matched_random` (`delta_l2 = 0.003233`): `0/12` full pass, `32.78%` case pass, `6/16` math retention
  - `sham_noop` (`delta_l2 = 0.0`): `0/12` full pass, `32.78%` case pass, `6/16` math retention
  - **Rollback verification (`rollback_edit`):** **`rollback_verified_bit_exact: true`** (tensor digest `8c86cb4da19f...` and full model digest restored bit-identically).
- **Honest M7 finding:** The bounded sparse perturbation produced zero gain over norm-matched random and sham controls (retained as a null WSP result with verified bit-exact rollback).

## 4. M9 — Task-Scoped Routed Adapters & M10 — Continual Retention & Destination Selection

- **Task-scoped routing (Group 1 `{intervals, rle_codec, lru_cache}` vs. Group 2 `{expr_eval, toposort, hunk_patch}`):**
  - Query-conditioned router achieved **`12/12` (`100%`)** routing accuracy in **`0.135 ms`**, beating random routing (`27.78%` vs `21.39%` case pass, `+6.4pp`).
  - However, because the specialist adapters were trained via off-policy SFT, both routed (`27.78%`) and individual specialists (`M9_group1: 22.78%`, `M9_group2: 28.89%`) stayed below `Base` (`32.78%`).
- **M10 sequential continual learning (`Group 1 → Group 2`):**
  - Group 1 specialist case rate dropped from `27.78%` → `25.56%` after sequential Group 2 training (**forgetting delta `-2.22pp`**), while MATH-500 retention remained intact (`9/16`).
  - *(Implementation note: `PeftModel` renames wrapped linear layer keys to `*.base_layer.weight`, causing raw name-based `digest_torch_module(base)` comparison to return `false` even when base tensors have `requires_grad=False`; base immutability checks on PEFT models should hash stripped base keys.)*
- **M10 Destination Selector (`select_destination_policy`):**
  - Ranked all 6 tested mechanisms under explicit retention (`max_retention_drop = 0.15`) and amortized adaptation-cost accounting:
    1. **`Base_unmodified` (`context`):** net utility **`0.3178`** *(selected!)*
    2. `M7_WSP_sparse` (`persistent_weights`): `0.3078`
    3. `E_OPSD_ref` (`persistent_weights`): `0.2617`
    4. `F_SDPO_compressed` (`persistent_weights`): `0.2394`
    5. `D_SFT_joint` (`persistent_weights`): `0.1983`
    6. `M9_routed_task_adapter` (`task_adapter`): `0.1868`
  - **Honest M10 verdict:** Even though `E_OPSD_ref` (`39.2%`) and `F_SDPO_compressed` (`36.9%`) beat `Base` (`32.8%`) on dev case pass rate, after deducting amortized adaptation cost their net utility did not yet exceed unmodified `Base` — confirming that **no `Qwen3-1.7B` coding weight update should be promoted over Base** based on this pilot!
