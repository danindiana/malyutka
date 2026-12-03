# M2 Decoding, Stopping & Empirical Reach Report

**Date:** 2026-12-02  
**Commit Base:** `1e9432e` (`v0.11.0` + M1 scaling baselines)  
**Protocol:** MALA-01 v0.1.0 (frozen SHA-256 verified; Nim authority kernel unmodified)  
**Telemetry Capture:** Local loopback proxy ([decoding_proxy.py](../evaluation/decoding_proxy.py)) recording exact server-reported `prompt_tokens`, `completion_tokens` (including thinking tokens), `cached_tokens`, `reasoning_chars`, and per-call latency while enforcing `local_no_forwarding: true`.

## 1. Experimental Design

- **Primary Student (`qwen3.5:2b`):** `ollama:sha256:0689d44085e06d165161a8a9a1731344278cfb5aade63a3c3dbdb48ab54b130a` (`1.9B Q8_0`, `100% GPU`, 14 GB). Evaluated on the 16-episode M1 development matrix (`--seed 101 --seed 102 --repeats 2`, 8 unique tasks × 2 repeats) across four decoding arms:
  - **Arm A (`A_2b_default`):** Ollama server defaults (`temperature=1.0`, `top_p=0.95`, `presence_penalty=1.5`, thinking ON).
  - **Arm B1 (`B1_2b_think_on_t02`):** `temperature=0.2`, `top_p=0.95`, `presence_penalty=0.0`, thinking ON.
  - **Arm B2 (`B2_2b_think_off_t07`):** `reasoning_effort="none"`, `temperature=0.7`, `top_p=0.95`, `presence_penalty=0.0`.
  - **Arm B3 (`B3_2b_think_off_t02`):** `reasoning_effort="none"`, `temperature=0.2`, `top_p=0.95`, `presence_penalty=0.0`.
- **Negative-Baseline Control (`nemotron-3-nano:4b-bf16`):** `ollama:sha256:4bc6e34d03fbad91da54a96ccf62d6fcba9d0efdf665219c2292cd1a42822394` (`4.0B F16`, `100% GPU`). Evaluated at `--seed 101 --repeats 1` across all 4 families with `reasoning_effort="none"`, `temperature=0.2` (**Arm B-nemo**) to test whether disabling server thinking mode resolves the pre-reboot `empty_assistant_reply` failure.
- **Batch manifest:** `$HOME/mala-runs/m2-ablation-batch-20261202-220437.json` (all 52 new episodes ingested into `experience/1` JSONL sidecars; `0` infrastructure errors).

## 2. Results — `qwen3.5:2b` Accuracy-vs-Cost & Failure Taxonomy

| Arm | Decoding Settings | Evaluable | Op. Pass | Func. Pass | Infra Err | `halt_correct_patch` | Wall (s) | Mean Wall / Ep (s) | Exact Completion Tokens | Exact Prompt Tokens (Cached) | Reasoning Chars | Tasks Solved (8) |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| **A** (`A_2b_default`) | `t=1.0`, `pp=1.5`, think ON | 16/16 | 6/16 (`37.5%`) | 12/16 (`75.0%`) | 0 | 6 | 153.20 | 9.58 | *(direct CLI)* | *(direct CLI)* | *(direct CLI)* | 5/8 |
| **B1** *(Selected Arm B)* | `t=0.2`, `pp=0.0`, think ON | 16/16 | **14/16 (`87.5%`)** | **15/16 (`93.75%`)** | 0 | **1** | **88.53** | 5.53 | 17,629 | 191,834 (171,859) | 30,712 | **7/8** |
| **B2** (`B2_2b_think_off_t07`) | `t=0.7`, `pp=0.0`, think OFF | 16/16 | 7/16 (`43.75%`) | 9/16 (`56.25%`) | 0 | 2 | 57.95 | 3.62 | 10,909 | 255,036 (233,986) | 0 | 5/8 |
| **B3** *(Fast Pareto)* | `t=0.2`, `pp=0.0`, think OFF | 16/16 | 10/16 (`62.5%`) | 12/16 (`75.0%`) | 0 | 2 | **43.98** | **2.75** | **8,358** | 181,349 (165,887) | 0 | 6/8 |

### Portfolio Empirical Reach (Finite-Sampling Estimate, Not Theoretical Bound)

- Across the 4-arm decoding portfolio (`A`, `B1`, `B2`, `B3`), **`qwen3.5:2b` solved 8/8 unique tasks (`100.0%` empirical reach)** without any weight updates or external teacher calls.

### Task-Clustered Paired Comparisons vs. Arm A (8 Tasks, Exact Sign-Flip Permutation, 5000 Cluster Bootstrap Draws)

*(Development pilot only — not confirmatory inference.)*

| Contrast | Mean Diff (Op. Pass) | Exact 2-Sided `p` | 95% Cluster Bootstrap CI |
|---|---:|---:|---|
| `A` → `B1` (`think_on_t02`) | **`+0.5000`** | **`0.03125`** | `[+0.2500, +0.7500]` |
| `A` → `B2` (`think_off_t07`) | `+0.0625` | `1.00000` | `[-0.1875, +0.3125]` |
| `A` → `B3` (`think_off_t02`) | `+0.2500` | `0.25000` | `[+0.0625, +0.5000]` |

## 3. Results — `nemotron-3-nano:4b-bf16` Thinking-Off Control

- **Arm B-nemo (`reasoning_effort="none"`, `temperature=0.2`, seed `101`, 4 families):**
  - `4/4` evaluable, **`3/4` operational passes (`75.0%`)**, `0` infrastructure errors, **`0` `empty_assistant_reply` failures** (`19` tool calls across `23` API calls, `1,384` exact completion tokens, `23.05s` total latency):
    - `parser-101` (`9M14-82a494e6`): `PASS` (`24/24`, `5.72s`)
    - `aggregate-101` (`9M14-f2462070`): `PASS` (`24/24`, `4.87s`)
    - `dependency-101` (`9M14-e85a4f0e`): `PASS` (`24/24`, `4.87s`)
    - `clamp-101` (`9M14-a36e8120`): `FAIL` (`oracle_mismatch`, `10/24`, `8.02s`, `4` tool calls — non-empty reply, did not patch correctly)
- **Hypothesis verdict:** **Supported (for `empty_assistant_reply`).** Disabling server thinking mode via `reasoning_effort="none"` completely eliminated the empty-content failure mode and restored functional tool calling across 3 of 4 families.

## 4. Key Takeaways & Development-Selected Arm B

1. **Why M2 must precede weight edits:** Fixing `qwen3.5:2b`'s default decoding parameters (`temperature 1.0 → 0.2`, `presence_penalty 1.5 → 0.0`, keeping thinking ON -> **Arm B1**) improved operational pass rate by **`+50.0` percentage points (`37.5% → 87.5%`)**, reduced wall time by **`42%` (`153.2s → 88.5s`)**, and cut `step_budget_or_repeat_halt_correct_patch` failures from `6` down to `1` — with **zero** training or weight modification.
2. **Thinking trade-off on `qwen3.5:2b`:** At `temperature=0.2`, keeping thinking ON (`B1`) achieves higher operational accuracy (`87.5%` vs `62.5%` for `B3`) at roughly `2.1×` the exact completion tokens (`17,629` vs `8,358`) and `2.0×` wall time (`88.5s` vs `44.0s`). Both `B1` (accuracy-selected) and `B3` (cost-selected) sit on the Pareto frontier and strictly dominate Arm A (`37.5%`, `153.2s`).
3. **Next M2/M3 gate:** Freeze **Arm B1** as the development-selected baseline `B` for `qwen3.5:2b`, and construct harder non-pilot coding tasks + a sealed holdout split before measuring any M4–M10 adaptation gains over `B1`.
