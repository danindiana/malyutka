# M2/M8 Independent Coding Dev & Deterministic Operator Ablation Report

**Date:** 2026-12-03  
**Suite:** MALA-02 additive non-pilot coding suite ([coding_suite.py](../evaluation/coding_suite.py), [coding_runner.py](../evaluation/coding_runner.py)) — 6 novel multi-file Python families (`intervals`, `rle_codec`, `lru_cache`, `expr_eval`, `toposort`, `hunk_patch`), 12 `dev` tasks (seeds `401`–`402`), 30 hidden oracle cases each, verified in read-only network-unshared `bwrap`.  
**Sealed Holdout Status at Time of Run:** **UNTOUCHED** (`$HOME/mala-runs/mala02-sealed-holdout-manifest.json`, `sha256: 2d5cfa944f2901f5ae165ab041db0f731f1c66ab13750ba0a540bde8944067db`, 18 tasks).  
**Nim Authority Kernel Modified:** `false` (M8 operator runs purely as an advisory data hook in the local loopback proxy; never grants tools, never alters policy/permissions/sandbox).

## 1. Negative Finding Retained (`qwen3.5:2b` Under `presence_penalty = 0.0`)

Before running `qwen3.5:4b`, an initial dev sweep on `qwen3.5:2b` (`$HOME/mala-runs/m8-dev-2b-20261202-225357`) revealed two important empirical boundaries:
1. **`qwen3.5:2b` floor on harder multi-file tasks:** Under `A_default`, `qwen3.5:2b` scored **`0/12`** operational passes (`0/12` functional, `663.9s`, `128,548` completion tokens, `0` infra errors; max partial oracle `15/30`).
2. **Infinite repetition hazard when setting `presence_penalty = 0.0`:** Although removing `presence_penalty` (`1.5 → 0.0`) boosted `qwen3.5:2b` on tiny MALA-01 fixtures, on harder MALA-02 multi-file tasks `temperature = 0.2, presence_penalty = 0.0` triggered runaway token repetition that hit Malyutka's `120s`/`180s` request timeouts on **`8/12`** tasks (`B1_think_on_t02`: `0/12` op., `8/12` `infrastructure_error`).

**Fix applied:** Retained a moderate anti-loop penalty (`presence_penalty = 0.5`) and an explicit per-request output ceiling (`max_tokens = 2048`), and evaluated the 6-arm M2/M8 matrix on `qwen3.5:4b` (which had hit `16/16` ceiling on MALA-01 but sits cleanly below ceiling on MALA-02).

## 2. Live 6-Arm M2/M8 Results on `qwen3.5:4b` (72 Episodes, 0 Infrastructure Errors)

**Artifact:** `$HOME/mala-runs/m8-dev-4b-20261202-233504/m8_dev_report.json` (`100% GPU`, Ollama `0.40.18`, `malyutka 0.11.0`, `bwrap`).

| Arm | Decoding Overrides | M8 Mode | Evaluable | Op. Pass | Func. Pass | Wall (s) | Exact Completion Tokens | Operator Triggers | Paired vs A (`p`, 95% CI) |
|---|---|---|---:|---:|---:|---:|---:|---:|---|
| **A_default** | `t=1.0, pp=1.5, max=2048`, think ON | `no_operator` | 12/12 | 1/12 (`8.3%`) | 3/12 (`25.0%`) | 506.5 | 71,058 | 0 | baseline |
| **B1_think_on_t02** *(Dev Winner)* | `t=0.2, pp=0.5, max=2048`, think ON | `no_operator` | 12/12 | **4/12 (`33.3%`)** | **4/12 (`33.3%`)** | 389.0 | 50,876 | 0 | `+25.0pp` (`p=0.25`, CI `[0.0, +50.0]`) |
| **B3_think_off_t02** | `t=0.2, pp=0.5, max=2048`, think OFF | `no_operator` | 12/12 | 1/12 (`8.3%`) | 2/12 (`16.7%`) | **303.7** | **42,530** | 0 | `0.0pp` (`p=1.00`) |
| **I_active** | Same as `B1` | `active` | 12/12 | 3/12 (`25.0%`) | 3/12 (`25.0%`) | **359.3** | **50,476** | 34 | `+16.7pp` vs A (`-8.3pp` vs B1, `p=1.00`) |
| **I_gate_off** | Same as `B1` | `gate_off` | 12/12 | 3/12 (`25.0%`) | 3/12 (`25.0%`) | 509.9 | 72,316 | 0 | `+16.7pp` vs A (`-8.3pp` vs B1, `p=1.00`) |
| **I_sham** | Same as `B1` | `sham` | 12/12 | 3/12 (`25.0%`) | 3/12 (`25.0%`) | 401.9 | 56,786 | 33 | `+16.7pp` vs A (`-8.3pp` vs B1, `p=1.00`) |

- **6-arm portfolio empirical reach:** `4/12` unique tasks (`33.3%`: `intervals-401`, `intervals-402`, `lru_cache-402`, `toposort-401`). All 4 were solved by **Arm B1** alone.

## 3. Honest M2 & M8 Findings

1. **Thinking is genuinely essential on harder algorithmic coding:** Unlike tiny MALA-01 pilot tasks (where thinking-off `B3` still solved `62.5%`), on multi-file MALA-02 tasks disabling thinking (`B3_think_off_t02`) dropped `qwen3.5:4b` from **`33.3% → 8.3%`** (`1/12`).
2. **Decoding calibration transfers across benchmarks (when bounded):** `B1_think_on_t02` (`t=0.2, pp=0.5, max_tokens=2048`) quadrupled operational pass rate over `A_default` (`1/12 → 4/12`, `+25.0pp`) while simultaneously cutting wall time `-23%` (`506.5s → 389.0s`) and completion tokens `-28%` (`71,058 → 50,876`).
3. **M8 operator negative accuracy result (retained):** The narrow external advisory operator (`I_active`, firing `34` times via `detect_repeated_actions` + env hints) **did NOT beat plain `B1` (`3/12` vs `4/12`) or `I_gate_off`/`I_sham` (`3/12` each)** on accuracy, although it did reduce wall time (`-29.5%` vs `I_gate_off`, `-10.6%` vs `I_sham`) and completion tokens (`-30.2%` vs `I_gate_off`, `-11.1%` vs `I_sham`). Per `MODEL-SYLLABUS.md` §2 M8, we retain this negative accuracy result and keep **Arm B1** as the dev-selected winner for M11 confirmatory testing.
