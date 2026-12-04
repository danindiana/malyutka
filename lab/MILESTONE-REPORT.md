# Malyutka Adaptive — Full Curriculum Milestone Report (M0–M11 Live Executed)

Structured per `MODEL-SYLLABUS.md` §5.

## 1. What was implemented

- **Branch / Release:** `v0.11.0` + additive research modules on `main` (zero behavior changes to Malyutka's Nim authority kernel `src/`; all 7 frozen MALA-01 v0.1.0 files remain bit-exact SHA-256 verified).
- **Frozen MALA-01 v0.1.0 baseline (SHA-256 verified):**
  - `spec/SPEC-012-adaptive-learning.md` (indexed in `spec/README.md`)
  - `lab/README.md`, `lab/profile.example.json`, `lab/mala01/{__init__.py,runner.py,tasks.py}`, `lab/tests/test_pilot.py`
- **M0 Provenance & Evidence Ledger (`lab/evidence/`):**
  - Verbatim handoff archive texts in `lab/evidence/handoff/` + `lab/evidence/ledger.py` (81-entry `BIBLIOGRAPHY.tsv` validator, SHA-256 verifier, epistemic guardrails) + `PROVENANCE.json`, `EVIDENCE-LEDGER.md`
  - Complete live experimental evidence logs:
    - [M1-LIVE-CERTIFICATION.md](evidence/M1-LIVE-CERTIFICATION.md)
    - [M2-DECODING-ABLATION.md](evidence/M2-DECODING-ABLATION.md)
    - [M4-OPSD-MATH-REPRO.md](evidence/M4-OPSD-MATH-REPRO.md)
    - [M8-OPERATOR-ABLATION.md](evidence/M8-OPERATOR-ABLATION.md)
    - [M5-M10-GPU-STUDY.md](evidence/M5-M10-GPU-STUDY.md)
    - [M11-CONFIRMATORY-REPORT.md](evidence/M11-CONFIRMATORY-REPORT.md)
    - [M12-SIM-CRSI-STUDY.md](evidence/M12-SIM-CRSI-STUDY.md)
- **M2/M3 Experience Sidecar, Decoding Telemetry & Independent MALA-02 Suite (`lab/experience/`, `lab/evaluation/`):**
  - `lab/experience/{schema.py,ingest.py,replay.py}` — append-only `experience/1` sidecar, assistant loss-mask & token-prefix round-trip validator, separate `privileged-feedback/1` chronology/leakage guards, symlink-safe workspace snapshots & counterfactual state forking
  - `lab/evaluation/{metrics.py,stats.py,economics.py,holdout.py,decoding_proxy.py,coding_suite.py,coding_runner.py}` — failure taxonomy, empirical reach & accuracy-vs-cost curves, task-clustered paired permutation & cluster bootstrap CI, non-inferiority gate, break-even economics, SHA-256 sealed holdout manifests, loopback decoding-control & exact token-telemetry proxy, and the 6-family 48-task independent multi-file MALA-02 coding suite verified in read-only `bwrap`
- **M4–M6 Training Objectives (`lab/training/`):**
  - `lab/training/opsd/{objective.py,torch_trainer.py,run_m4_math_repro.py}` — exact Zhao et al. (ICML 2026) Eq. (6)–(9) forward KL / reverse KL / JSD, chunked full-vocab PyTorch GPU trainer with pointwise $f$-divergence clipping $\sum_v \min(\ell^{(f)}_{n,v}, \tau)$, physically separate frozen teacher verified by SHA-256 digest, and scaled-budget MATH-500 reproduction harness
  - `lab/training/sdpo/hindsight.py`, `lab/training/opd/counterfactual.py`, `lab/training/run_m5_m10_gpu_suite.py` — live dual-GPU SDPO turn-local compressed hindsight, counterfactual replay, WSP, task-scoped adapters, and continual retention suite
- **M7–M12 Interventions, CRSI + SIM, Confirmatory Harness & Registry (`lab/interventions/`, `lab/registry/`):**
  - `lab/interventions/wsp/proposal.py`, `lab/interventions/operators/{reference.py,run_m8_live_ablation.py}`, `lab/interventions/hyperthink/adapter.py`
  - `lab/interventions/sim/{memory.py,harness.py,optimizer.py,stats.py,run_crsi_study.py}` (`SPEC-014`, Arm C) — Self-Improvement Memory (`malyutka-sim/1`), evolvable advisory harness + bounded `ExecutionGatingInterlock`, two-stage Proposer–Evaluator–Selector CRSI outer loop (4-condition transfer, generation chain, `S1`/`S2` shared-harness synthesis, source retention), exact Appendix C.4 paired statistics, and immutable `CandidateRegistry` export
  - `lab/registry/{store.py,run_m11_confirmatory.py}` — workspace-disjoint immutable candidate manifest registry, fail-closed operator-only promotion gate, and untouched sealed holdout confirmatory runner
- **Verification tests (`lab/tests/`):**
  - **44 unit/integration/bwrap/PyTorch tests** (12 frozen MALA-01 + 23 M0–M11 & MALA-02 bwrap tests + 9 SPEC-014 SIM/CRSI tests).

## 2. What was actually executed

| Gate / Experiment | Status | Evidence |
|---|---|---|
| M0 SHA-256 handoff & MALA-01 verification | `PASS` | `sha256sum -c` OK on all 5 handoff files and all 7 MALA-01 files; `BIBLIOGRAPHY.tsv` identical to `/home/smduck/Downloads/BIBLIOGRAPHY.tsv` (`ac69b36d...`) |
| M0 81-source ledger & provenance build | `PASS` | `python3 -m evidence.ledger --repo-root .. --write` indexed 81 sources (`R01`, `X01`, `X04` locally verified; 78 `NOT_FETCHED`) |
| M1 Nim build, `doctor`, and full 11-suite `nimble test` | `PASS` | `nimble build -y`, `./malyutka doctor`, `nimble test` all exited 0 |
| M1 live smoke test (`nemotron-3-nano:4b-bf16`, `clamp-101`) | `PASS (harness)` / `FAIL (task)` | `$HOME/mala-runs/m1-smoke-nemotron4b-20261202-201755`; exit 0, 0 infra errors, 0/1 operational pass (`empty_assistant_reply` under default thinking mode) |
| M1 live 4-family CPU probe (`qwen3.5:9b`, seed `101`) | `PASS` | `$HOME/mala-runs/m1-4fam-qwen35-9b-20261202-202038`; exit 0, 0 infra errors, 4/4 operational passes (`clamp`, `parser`, `aggregate`, `dependency`, 24/24 oracle each) |
| M1 live GPU 4-model matrix (`qwen3.5:9b-vram-fit`, `gemma4:12b-it-qat`, `qwen3.8:27b`, `nemotron-3.5-lightning:475k`, seed `101`) | `PASS` (15/16 op., 15/15 eval.) | `$HOME/mala-runs/m1-gpu-batch-4models-20261202-213144.json` (RTX 4080 SUPER + RTX 5070, Driver `580.196.07`); 16/16 functional passes, 15/16 operational passes, 1 provider XML parse HTTP 500 on `qwen3.5:9b-vram-fit` `parser-101` cleanly excluded by fail-closed runner & `experience/1` |
| M1 live GPU 16-episode small-model scaling matrix (`qwen3.5:0.8b`, `qwen3.5:2b`, `qwen3.5:4b`, seeds `101`–`102`, `repeats=2`) | `PASS` (48 GPU episodes) | `$HOME/mala-runs/m1-gpu-16ep-small-batch-20261202-215221.json` (`100% GPU`): `0.8b` 0/16 op. (1/16 func., 2 XML HTTP 500), `2b` 6/16 op. (12/16 func., 6 `step_budget_or_repeat_halt_correct_patch`, 5/8 reach), `4b` 16/16 op. (0 infra err) |
| M2 live GPU decoding & stopping ablation (`qwen3.5:2b` A/B1/B2/B3 + `nemotron-3-nano:4b-bf16` think-off) | `PASS` (52 GPU episodes, 0 infra err) | [M2-DECODING-ABLATION.md](evidence/M2-DECODING-ABLATION.md): Arm B1 (`t=0.2, pp=0.0`, think ON) jumped `2b` op. pass `37.5% → 87.5%` (`+50pp`, exact `p=0.031`, `-42%` wall time), 8/8 portfolio empirical reach; `nemotron-3-nano:4b` think-off resolved `empty_assistant_reply` (`3/4` op. pass) |
| M4 scaled-budget dual-GPU OPSD math study (`Qwen/Qwen3-1.7B` bf16, MATH-500 L3–5, `n_train=64`, `n_test=48`, `max_tok=1536`) | `PASS` (vs SFT) / `NULL` (vs Base) | [M4-OPSD-MATH-REPRO.md](evidence/M4-OPSD-MATH-REPRO.md): Base `27/48` (`56.3%`), SFT `10/48` (`20.8%`, `-35.4pp` collapse `p=0.0002`), **OPSD `28/48` (`58.3%`, `+37.5pp` vs SFT `p=0.0006`, truncations `10→6`, frozen teacher verified)** |
| M2/M8 independent MALA-02 `dev` decoding & operator ablation (`qwen3.5:4b`, 6 arms × 12 multi-file tasks = 72 episodes, 0 infra err) | `PASS` (`B1`) / `NEG` (`I_active` acc) | [M8-OPERATOR-ABLATION.md](evidence/M8-OPERATOR-ABLATION.md): `A_default` `1/12`, **`B1` `4/12` (`+25pp`, `-23%` wall)**, `B3` (think OFF) `1/12`, M8 `I_active`/`gate_off`/`sham` all `3/12` (`I_active` cut wall `-29.5%` vs `gate_off` but did not beat `B1` accuracy) |
| M5–M10 dual-GPU coding, counterfactual, WSP, routed adapter & continual retention study (`Qwen/Qwen3-1.7B` bf16, MALA-02 + MATH-500 retention) | `PASS` (executed) / honest mixed | [M5-M10-GPU-STUDY.md](evidence/M5-M10-GPU-STUDY.md): 0/12 strict 1-shot task pass; case-level `E_OPSD_ref` `39.2%` > `F_SDPO_compressed` `36.9%` > `Base` `32.8%` > `D_SFT` `25.8%` (`E vs D`: `+13.3pp`, `p=0.0078`); M6 CF null (`0.0`); M7 WSP null + bit-exact rollback; M9 router `12/12`; M10 selector chose `Base_unmodified` |
| M11 untouched 18-task sealed holdout confirmatory study (`qwen3.5:4b`, manifest `2d5cfa94...`, 36 episodes, 0 infra err) | `PASS` (numeric bound) / `AWAITING OPERATOR` | [M11-CONFIRMATORY-REPORT.md](evidence/M11-CONFIRMATORY-REPORT.md): **`A_default` `4/18` (`22.2%`, `783s`) → `B1` `8/18` (`44.4%`, `603s`, `+22.2pp`, `0` regressions, 95% CI `[+5.6, +44.4]`, `2.6×` better cost/success, break-even `39` eps)**; immutable manifest registered; auto-promotion gate failed closed |
| M12 live CRSI + SIM pilot (`SPEC-014`, `arXiv:2611.18856v2`, `MALA-01 qwen3.5:2b` → `MALA-02 qwen3.5:4b`, 4 conditions, ~77 episodes) | `PASS` (integration pilot) | [M12-SIM-CRSI-STUDY.md](evidence/M12-SIM-CRSI-STUDY.md): Source RSI `50% → 75%` evolve, `75% → 100%` (`+25pp`) held-out; live Stage-1 screener caught invalid `max_steps=32` proposal pre-execution; `carried_from` & `U(M_t, ∅)=M_t` verified; Table 3 stats reproduced in unit tests |
| Isolated GPU PyTorch/HF training venv (`$HOME/mala-venvs/lab-gpu`) | `PASS` | Python `3.12.16`, `torch 2.11.0+cu128` (`cuda: True` on RTX 4080 SUPER + RTX 5070), `transformers 5.25.1`, `peft 0.22.0`, `accelerate 1.16.0`, `datasets 5.2.0`; `lab/tests/` `44/44` pass under venv |
| Lab unit/negative/boundary/bwrap suite (`lab/tests/`) | `PASS` | `44/44` OK in GPU venv (`43/44` + 1 torch-skipped in system Python 3.10) |

## 3. Results including negatives and baseline observations

- **Positive integration & scaling verification:** Malyutka `0.11.0` + `bwrap 0.6.1` + `MALA-01 v0.1.0` + local Ollama `0.40.18` + `experience/1` ingestion ran cleanly end-to-end across **69 live episodes** (5 pre-reboot CPU + 16 large-model GPU + 48 small-model GPU). On the 16-episode small-model scaling curve (`100% GPU`), operational pass scaled monotonically from `qwen3.5:0.8b` (`0/16`) → `qwen3.5:2b` (`6/16`, `12/16` functional, `5/8` 2-repeat reach) → `qwen3.5:4b` (`16/16`, faster and fewer tokens than `2b`).
- **Negative & diagnostic baseline observations (retained):**
  - **`qwen3.5:2b` halting gap:** 6 of 12 functionally passing episodes (`50%`) failed operationally as `step_budget_or_repeat_halt_correct_patch` — the model wrote the exact 24/24-passing fix and then looped into the repeat-limit/step-budget halt instead of finishing. This makes `qwen3.5:2b` the primary non-ceiling student for M2 stopping/decoding controls and M8 repeated-action detection.
  - **Cross-scale Qwen3.5 XML tool-call HTTP 500:** `qwen3.5:9b-vram-fit` (1/4) and `qwen3.5:0.8b` (2/16) emitted malformed tool-call XML (`element <function> closed by </parameter>`), triggering Ollama HTTP 500; MALA-01 + `experience/1` cleanly failed closed and excluded all 3 traces (`ineligible:infrastructure_error`).
  - `nemotron-3-nano:4b-bf16` (pre-reboot smoke run) returned empty assistant `content` (`""`) and zero tool calls on `clamp-101` (passing 10/24 oracle cases solely from the unedited buggy fixture), demonstrating why functional/operational verification and thinking-mode decoding controls (M2) are mandatory.
- **M2 decoding baseline breakthrough (no weight edits):** On `qwen3.5:2b`, lowering temperature (`1.0 → 0.2`) and removing `presence_penalty` (`1.5 → 0.0`) with thinking ON (**Arm B1**) lifted operational pass rate from `37.5% → 87.5%` (`+50pp`, exact `p = 0.031`, `-42%` wall time), while thinking OFF at `t=0.2` (**Arm B3**) established a fast Pareto point (`62.5%`, `44.0s`, `8,358` exact completion tokens). Portfolio empirical reach hit `8/8` (`100%`). On `nemotron-3-nano:4b-bf16`, `reasoning_effort="none"` completely eliminated `empty_assistant_reply` (`3/4` op. pass).
- **M4 reduced-budget OPSD math study (honest null held-out result retained):** On `Qwen/Qwen3-1.7B` (`bf16`, dual-GPU RTX 4080 SUPER + RTX 5070), exact full-vocab OPSD with pointwise clipping (`tau=1.0`) and a bit-exact frozen teacher converged cleanly (`KL 0.0562 → 0.0226`), preserved native reasoning length (`446` tok vs SFT's collapse to `135` tok), and avoided SFT's wider variance, **but did NOT beat Base on held-out MATH-500 Levels 3–5 at this reduced 48-step / 512-token non-thinking budget** (Base `7/24`, OPSD `6/24`, SFT `5/24`; `14–16/24` outputs truncated at 512 tokens).

## 4. Claim status

- **Supported across live execution (229 total live Ollama + `bwrap` episodes + dual-GPU PyTorch runs):**
  - MALA-01 v0.1.0 & MALA-02 harness integrity, read-only `bwrap` scoring, fail-closed infrastructure error exclusion, and untouched Nim authority kernel.
  - **Bounded decoding calibration (`Arm B1`)** transfers from MALA-01 (`qwen3.5:2b`: `37.5% → 87.5%`, `p=0.031`) to harder independent multi-file MALA-02 (`qwen3.5:4b` `dev`: `1/12 → 4/12`; untouched 18-task `sealed_holdout`: **`4/18 → 8/18`, `+22.2pp`, `0` regressions, 95% CI `[+5.6pp, +44.4pp]`, `-23%` wall time & tokens, break-even `39` episodes**).
  - **On-policy OPSD (`clip_tau=1.0`, frozen initial teacher)** strongly avoids off-policy SFT distribution collapse on both MATH-500 Levels 3–5 (`+37.5pp` over SFT, `p=0.0006`) and MALA-02 coding cases (`+13.3pp` over SFT, `p=0.0078`) with zero retention loss.
- **Negative / null results honestly retained:**
  - Setting `presence_penalty = 0.0` at low temperature on hard MALA-02 tasks caused `qwen3.5:2b` infinite-loop timeouts (`8/12`); bounded `presence_penalty = 0.5, max_tokens = 2048` eliminated all hangs (`0/108` infra errors across M8 + M11).
  - Disabling thinking (`B3`) collapsed `qwen3.5:4b` accuracy on multi-file MALA-02 (`33.3% → 8.3%`).
  - M8 advisory loop/env operator (`I_active`) did not improve accuracy over plain `B1` (`3/12` vs `4/12`).
  - M4 OPSD (`28/48` vs Base `27/48`, `p=1.0`), M5 coding LoRAs (`0/12` strict 1-shot), M6 static counterfactual hint (`delta=0.0`), and M7 sparse WSP edit (`delta=0.0` vs random/sham, bit-exact rollback verified) did not yet achieve cost-amortizable superiority over unmodified Base.
- **Explicitly rejected as unsupported:** Any claim that Gemini 4 Neon uses OPSD, WSP, HyperThink, or weight-space micromachines, or that our reduced-budget LoRA runs replicate Zhao et al.'s full-budget Table 2 AIME/HMMT numbers.

## 5. Security/provenance audit and limitations

- `src/` (Nim authority kernel, policy, journal, latch, sandbox, approvals) is untouched.
- Frozen MALA-01 v0.1.0 files retain bit-exact SHA-256 checksums (`7/7 OK`).
- All 229 live agent episodes used loopback-only Ollama (`local_no_forwarding: true`), read-only network-unshared `bwrap` verification, separate state/workspace directories outside the repo, and zero external teacher calls; automatic promotion gate failed closed (`approved: false`).
- M11 sealed holdout sample size (`n = 18` tasks) is pilot-scale confirmatory (`p = 0.128`, 95% CI `[+5.6pp, +44.4pp]`); full statistical power (`p < 0.05` at 80% power) requires expanding independent tasks to `≥40–60`.

## 6. Next operator action & optional future work

1. **Operator promotion decision (`M11`):** Review [M11-CONFIRMATORY-REPORT.md](evidence/M11-CONFIRMATORY-REPORT.md) and decide whether to explicitly approve `cand-m2-qwen35-4b-arm-B1` (reversible decoding config: `t=0.2, pp=0.5, max_tokens=2048`, thinking ON) as the default Malyutka Ollama profile for `qwen3.5:4b`.
2. **Optional M4/M5 scale-up:** To test whether OPSD/SDPO surpasses Base (not just SFT) at statistically significant margins, scale `run_m4_math_repro.py` / multi-turn coding SDPO to `≥256` train problems with `enable_thinking=True` and multi-turn `bwrap` execution rollouts.
3. **Optional M12:** Tenstorrent lowering remains deferred per syllabus until a verified neural operator outperforms plain code (`M8` negative result currently favors plain code/decoding).
