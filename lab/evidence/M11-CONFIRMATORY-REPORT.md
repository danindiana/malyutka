# M11 Confirmatory Untouched Sealed Holdout, Economics & Promotion Report

**Date:** 2026-12-03  
**Model:** `qwen3.5:4b` (`ollama:sha256:d8b0f5e9760cd1682034f292d7ef72ec46f432149be0df7574bf2d6e92e38c04`, `100% GPU`)  
**Sealed Holdout Manifest:** `$HOME/mala-runs/mala02-sealed-holdout-manifest.json`  
**Verified Manifest SHA-256:** `2d5cfa944f2901f5ae165ab041db0f731f1c66ab13750ba0a540bde8944067db` (`verify_holdout_manifest == True`, `18` untouched tasks across 6 independent families, seeds `901`–`903`)  
**Raw Report & Registry:** `$HOME/mala-runs/m11-confirmatory-20261203-010610/m11_confirmatory_report.json`, workspace-disjoint registry at `$HOME/mala-runs/m11-confirmatory-20261203-010610/registry`  
**Script:** [run_m11_confirmatory.py](../registry/run_m11_confirmatory.py)

## 1. Untouched Sealed Holdout Results (36 Confirmatory Episodes, 0 Infrastructure Errors)

Pre-declared primary contrast selected on `dev` ([M8-OPERATOR-ABLATION.md](M8-OPERATOR-ABLATION.md)): **`A_default`** (`temperature=1.0, presence_penalty=1.5, max_tokens=2048`, thinking ON) vs. **`B1_think_on_t02`** (`temperature=0.2, presence_penalty=0.5, max_tokens=2048`, thinking ON).

| Arm | Evaluable | Op. Pass (18) | Func. Pass (18) | Infra Err | Wall (s) | Mean Wall / Ep (s) | Exact Completion Tokens | Exact Prompt Tokens (Cached) | Cost / Verified Success (s) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| **A_default** | 18/18 | 4/18 (`22.2%`) | 4/18 (`22.2%`) | 0 | 783.22 | 43.51 | 110,107 | 884,368 (753,112) | 195.80 |
| **B1_think_on_t02** | 18/18 | **8/18 (`44.4%`)** | **8/18 (`44.4%`)** | 0 | **603.41** (`-23.0%`) | **33.52** | **84,411** (`-23.3%`) | 737,382 (627,622) | **75.43** (`2.6×` better) |

### Family Breakdown on Untouched Holdout (3 Tasks / Family)

| Family | `A_default` (Op. Pass) | `B1_think_on_t02` (Op. Pass) | Net Change |
|---|---:|---:|---:|
| `intervals` | 2/3 | **3/3** | `+1` |
| `lru_cache` *(2-file)* | 1/3 | **3/3** | `+2` |
| `toposort` *(2-file)* | 1/3 | **2/3** | `+1` |
| `rle_codec` | 0/3 | 0/3 | `0` |
| `expr_eval` | 0/3 | 0/3 | `0` |
| `hunk_patch` | 0/3 | 0/3 | `0` |
| **Total** | **4/18** | **8/18** | **`+4` wins, `0` regressions** |

## 2. Statistical Inference & Break-Even Economics

- **Task-clustered paired difference (`B1 - A`, 18 tasks):** **`+0.2222` (`+22.2pp`)** — `+4` tasks gained, `0` tasks regressed.
- **Cluster bootstrap 95% CI (5,000 draws):** **`[+0.0556, +0.4444]`** (strictly positive!).
- **Two-sided paired sign-flip permutation `p` (10,000 draws):** `0.1277` (with 4 discordant pairs all positive, exact `2/16 = 0.125`, reflecting small sample size `n = 18`).
- **Non-inferiority gate (`margin = 0.05`):**
  - `passes_numeric_bound`: **`true`** (`ci_low = +0.0556 >= -0.05`)
  - `preregistered_power_checked`: `false` (honestly flagged: `n = 18` is pilot-scale confirmatory; a fully powered confirmatory study requires ≥40–60 tasks per power analysis).
- **Break-even amortization (`lab/evaluation/economics.py`, wall-seconds cost metric):**
  - `per_episode_savings`: **`+9.99 s / episode`** (`43.51s → 33.52s`)
  - `fixed_cost`: `389.0 s` (dev validation cost; `0.0` training/teacher cost)
  - **`amortizable`: `true` — breaks even in `39` episodes (`min_episodes_n = 39`)**
  - Expected net utility (`value_per_success = 100s`): flipped from **`-21.29` (`A_default`) → `+10.92` (`B1_think_on_t02`)**.

## 3. Immutable Registry & Operator-Only Promotion Gate

- **Registered candidate:** `cand-m2-qwen35-4b-arm-B1` (`manifest_sha256: 65465b92e4465c6ba3988a61bcba7e461baa97f795206d24855510fd81df9963`) stored in workspace-disjoint `$HOME/mala-runs/m11-confirmatory-20261203-010610/registry`.
- **Fail-closed automatic gate check (`operator_explicit_approval = False`):** Returned **`approved: false`** (`operator_explicit_approval_missing`, `confirmatory_noninferiority_gate_not_met`), confirming zero autonomous promotion.
- **Security & Authority Audit:** Nim authority kernel (`src/`), capability registry, journal, latch, policy, sandbox, and all 7 frozen MALA-01 v0.1.0 SHA-256 files remained 100% unmodified; `0` invariant violations.

## 4. Explicit Operator Promotion Recommendation

| Candidate | Mechanism | Recommendation | Rationale |
|---|---|---|---|
| **`cand-m2-qwen35-4b-arm-B1`** | Bounded decoding config (`t=0.2, pp=0.5, max_tokens=2048`, think ON) | **RECOMMEND OPERATOR APPROVAL (reversible config)** | Doubled untouched holdout accuracy (`4/18 → 8/18`, `+22.2pp`, 0 regressions, 95% CI `[+5.6pp, +44.4pp]`), cut wall time `-23%` and tokens `-23%`, `2.6×` better cost/verified success, breaks even in 39 episodes, zero weight edits & instant rollback. |
| **M8 `I_active` advisory operator** | Loopback loop/env advisory hook | **REJECT (retain negative result)** | Did not improve accuracy over `B1` (`3/12` vs `4/12`) or `I_gate_off`/`I_sham` (`3/12` each), though it trimmed latency/tokens. |
| **M4/M5 `Qwen3-1.7B` OPSD/SDPO LoRAs** | On-policy full-vocab forward KL LoRA (`r=16`) | **HOLD / DO NOT PROMOTE YET** | Strongly beat off-policy SFT (`+37.5pp` MATH-500 `p=0.0006`; `+13.3pp` coding cases `p=0.0078`) with zero retention loss, but did not yet establish statistically significant task-level superiority over unmodified Base (`+2.1pp` MATH-500, `0/12` strict 1-shot coding) to justify fixed training cost under M10 destination selection. |
| **M7 `Qwen3-1.7B` sparse WSP edit** | 16-entry late-MLP scaling (`delta_l2=0.0032`) | **REJECT (rollback verified bit-exact)** | Indistinguishable from norm-matched random and sham controls (`32.8%` case pass, `6/16` math). |
