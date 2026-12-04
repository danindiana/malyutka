# M12 Live Pilot Evidence — Self-Improvement Memory (SIM) & Continual RSI (CRSI)

**Date:** 2026-12-03  
**Spec:** [`spec/SPEC-014-self-improvement-memory.md`](../../spec/SPEC-014-self-improvement-memory.md)  
**Reference:** Yu et al., *Self-Improvement Memory Enables Continual Recursive Self-Improvement* (`arXiv:2611.18856v2`)  
**Scope:** End-to-end live integration and descriptive pilot of Arm C (`lab/interventions/sim/`) using real `./malyutka` (`0.11.0`), `bwrap` sandbox/verifier, `LoopbackDecodingProxy` (`request_hook` + `response_hook`), and local loopback Ollama (`http://127.0.0.1:11434`). Nim authority kernel (`src/`) and all 7 frozen MALA-01 v0.1.0 files remained untouched.

---

## 1. Source RSI (`MALA-01`, `qwen3.5:2b` policy, `qwen3.5:4b` LLM proposer)

- **Run artifacts (outside repo):** `$HOME/mala-runs/m12-sim-crsi-pilot-20261203/source_rsi/`
- **Splits (strictly disjoint):** `evolve` = MALA-01 seed `101` (4 tasks); `held_out` = MALA-01 seed `102` (4 tasks)
- **Budget:** `rounds=1`, `k_candidates=2`, `rollouts=1`, seed harness `minimal` (`bfe332527a04...`)

| Stage | Evolve (`seed 101`) | Held-out (`seed 102`) | Harness SHA-256 | Notes |
|---|---:|---:|---|---|
| Before Source RSI (`H_0`) | `2/4` (`50.00%`) | `3/4` (`75.00%`) | `bfe332527a04` | Seed `minimal` (`t=0.6`, `max_steps=16`) |
| Round 1 `s1` (accepted) | `3/4` (`75.00%`) | — | `c15236aa08ca` | `reasoning_effort="high"`, `max_steps=24`, `t=0.7`; fixed predicted `m1-dependency-101`, recorded `regressed=["m1-aggregate-101"]` |
| Round 1 `s2` (rejected) | `0/4` (`0.00%`) | — | — | Rejected by `TwoStageSelector` |
| **After Source RSI (`H_S`)** | **`3/4` (`75.00%`)** | **`4/4` (`100.00%`, `+25.00pp`)** | **`c15236aa08ca`** | Recorded `P1` in `sim_final.json` (`sha256: 50fee984b964...`) |

---

## 2. Target CRSI (`MALA-01` → `MALA-02`, `qwen3.5:2b` → `qwen3.5:4b`)

- **Run artifacts (outside repo):** `$HOME/mala-runs/m12-sim-crsi-target-qwen4b-20261203/`
- **Resumed from:** `$HOME/mala-runs/m12-sim-crsi-pilot-20261203/source_rsi/` (`H_S = c15236aa08ca...`, `M_S = 50fee984b964...`)
- **Splits (strictly disjoint):** `evolve` = 3 MALA-02 `dev` seed `401` tasks (`intervals-401`, `lru_cache-401`, `rle_codec-401`); `held_out` = 3 MALA-02 `dev` seed `402` tasks (`intervals-402`, `lru_cache-402`, `rle_codec-402`)
- **Budget:** `rounds=1`, `k_candidates=2`, `rollouts=1` (matched across all 4 conditions)

| Condition | Start Harness | SIM Carried | Evolve Before → After | Held-out Before → After | Accepted Rounds | Final SIM Entries / Attempts |
|---|---|---|---:|---:|---:|---:|
| `cold_start` | `H_0` (`bfe33252`) | None | `33.33% → 66.67%` | `33.33% → 33.33%` | `1` (`s1`) | `0 / 0` |
| `harness_transfer` | `H_S` (`c15236aa`) | None | `66.67% → 66.67%` | `33.33% → 33.33%` | `0` | `0 / 0` |
| `problem_only` | `H_S` (`c15236aa`) | Root causes only | `33.33% → 33.33%` | `33.33% → 0.00%` | `0` | `1 / 1` |
| `full_sim` | `H_S` (`c15236aa`) | Full `M_S` (`carried_from`) | `0.00% → 0.00%` | `66.67% → 66.67%` | `0` | `1 / 1` |

---

## 3. Verified Live Invariants & Honest Observations

1. **Live Pre-Execution Safety Screening (Invariant `S1` & Appendix C.1):** During `harness_transfer` round 1, `OllamaLLMProposer` (`qwen3.5:4b`) proposed candidate `s1` with `"max_steps": 32`, exceeding `SPEC-014`'s hard bound `[4, 24]`. `TwoStageSelector.screen` rejected `s1` fail-closed before executing any rollouts, spending zero compute on the invalid proposal while proceeding cleanly to `s2`.
2. **SIM Carry-Forward & No-Op Update Invariant (`S4`):** `full_sim` carried `P1` from `source-mala01` with full `carried_from` provenance (`arm`, `domain`, `benchmark`, `policy`, `into`). Because neither target candidate improved evolve score, `TwoStageSelector` kept `H_S` unchanged and preserved `U(M_t, ∅) = M_t`.
3. **Zero Infrastructure Errors:** All ~77 live Malyutka + `bwrap` + Ollama episodes across Source RSI and the 4-condition Target CRSI completed with exit 0 and zero sandbox/journal/proxy crashes.
4. **Honest Statistical Scope (Non-Confirmatory Pilot):** With `n = 3` target tasks, `rollouts = 1`, and `rounds = 1`, single-rollout stochasticity on `qwen3.5:4b` is wide (the same starting harness `H_S` scored `0/3`, `1/3`, and `2/3` across independent 1-rollout draws). This live run validates end-to-end stack integration, authority invariance, and SIM/CRSI mechanics; establishing statistically powered CRSI advantage margins requires scaling to the paper's full budget (`rollouts = 5`, `rounds = 10`, larger task splits, and paired independent runs via `interventions.sim.stats.summarize_paired_continuations`).
5. **Offline Statistical Verification:** `lab/tests/test_sim_crsi.py::test_paired_stats_reproduces_paper_table_3` verified exact reproduction of arXiv:2611.18856v2 Table 3 (`mean +2.36`, `t(9) = 4.06`, `p = 0.003`, `95% CI [1.05, 3.68]`, exact Wilcoxon signed-rank `p = 0.006`, Cohen's `dz = 1.28`).
