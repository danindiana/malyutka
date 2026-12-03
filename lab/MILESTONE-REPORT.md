# Malyutka Adaptive — Milestone Report (M0–M1 Live + M2–M11 Lab Scaffolding)

Structured per `MODEL-SYLLABUS.md` §5.

## 1. What was implemented

- **Branch / Release:** `feat/mala01-adaptive-lab` (branched from `main` @ `78296a8`, `v0.10.0`), merged and released as `v0.11.0` per explicit operator instruction.
- **Nim authority kernel (`src/`):** Behavior unchanged (only release version constants bumped `0.10.0` → `0.11.0` in `src/malyutka.nim` and `src/malyutka/mcp.nim` for the operator-requested release).
- **Frozen MALA-01 v0.1.0 baseline (SHA-256 verified):**
  - `spec/SPEC-012-adaptive-learning.md` (indexed in `spec/README.md`)
  - `lab/README.md`, `lab/profile.example.json`, `lab/mala01/{__init__.py,runner.py,tasks.py}`, `lab/tests/test_pilot.py`
- **M0 Provenance & Evidence Ledger (`lab/evidence/`):**
  - Verbatim handoff archive texts in `lab/evidence/handoff/` (`MODEL-SYLLABUS.md`, `BIBLIOGRAPHY.md`, `BIBLIOGRAPHY.tsv`, `SHA256SUMS`, `MALA-01-v0.1.0.SHA256SUMS`)
  - `lab/evidence/ledger.py` — strict 81-entry `BIBLIOGRAPHY.tsv` parser, SHA-256 verifier, syllabus module mapper (M0–M12), and ledger generator
  - Generated `lab/evidence/PROVENANCE.json`, `lab/evidence/EVIDENCE-LEDGER.md`, `lab/evidence/M1-LIVE-CERTIFICATION.md`
- **M2/M3 Experience Sidecar & Evaluation (`lab/experience/`, `lab/evaluation/`):**
  - `lab/experience/{schema.py,ingest.py,replay.py}` — append-only `experience/1` sidecar, assistant loss-mask & token-prefix round-trip validator, separate `privileged-feedback/1` chronology/leakage guards, symlink-safe workspace snapshots & counterfactual state forking
  - `lab/evaluation/{metrics.py,stats.py,economics.py,holdout.py,decoding_proxy.py}` — failure taxonomy, empirical reach & accuracy-vs-cost curves, task-clustered paired permutation & cluster bootstrap CI, non-inferiority gate, break-even economics, sealed holdout manifest hashing, and loopback-only decoding-control & exact token-telemetry proxy
- **M4–M6 Training Objectives (`lab/training/`):**
  - `lab/training/opsd/{objective.py,torch_trainer.py,run_m4_math_repro.py}` — exact Zhao et al. (2026) Eq. (6)–(9) forward KL / reverse KL / JSD, per-token pointwise $f$-divergence clipping $\sum_v \min(\ell^{(f)}_{n,v}, \tau)$, detached-teacher analytical gradients, chunked full-vocab PyTorch GPU trainer, frozen-teacher digest guard, Appendix C token categories, Figure 2 non-leaking prompt builder, and reduced-budget GPU MATH-500 reproduction harness
  - `lab/training/sdpo/hindsight.py` — SDPO turn-local hindsight arms (`no_feedback`, `raw_demonstration`, `compressed_hindsight`) with causal chronology and failure-trajectory coverage checks
  - `lab/training/opd/counterfactual.py` — vocabulary/channel alignment validator (refuses to label chat text or top-$k$ logprobs as exact forward KL), paired task-clustered intervention value estimator, balanced episode-level randomized guard assignment
- **M7–M11 Interventions & Registry (`lab/interventions/`, `lab/registry/`):**
  - `lab/interventions/wsp/proposal.py` — declarative allowlisted tensor-edit validator, disposable-copy applier, bit-exact rollback verifier, norm-matched random & sham controls
  - `lab/interventions/operators/reference.py` — deterministic reference operators (repeated-action detector, structured tool-call validator, bounded AST arithmetic verifier) and gated ablation harness (`active`, `gate_off`, `sham`, `no_operator`)
  - `lab/interventions/hyperthink/adapter.py` — task-scoped conditional delta session with immutable base-weight verification & mandatory per-task reset, plus M10 destination policy selector
  - `lab/registry/store.py` — workspace-disjoint immutable candidate manifest registry and operator-only promotion gate
- **Verification tests (`lab/tests/`):**
  - Frozen `test_pilot.py` (12 tests) + `test_evidence.py`, `test_experience_and_eval.py`, `test_training.py`, `test_interventions_and_registry.py` (18 additional tests; 30 total).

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
| M4 reduced-budget GPU OPSD math reproduction (`Qwen/Qwen3-1.7B` bf16, MATH-500 Levels 3–5, Base vs SFT vs OPSD) | `PASS` (infra) / `NULL` (held-out gain) | [M4-OPSD-MATH-REPRO.md](evidence/M4-OPSD-MATH-REPRO.md): exact full-vocab forward KL + pointwise clip (`tau=1.0`, `6.3/3.7 GiB` dual-GPU, frozen teacher SHA-256 verified); held-out test (24) Base `7/24`, SFT `5/24`, OPSD `6/24` (null at 48 steps / 512-tok ceiling where 14–16/24 outputs truncated) |
| Isolated GPU PyTorch/HF training venv (`$HOME/mala-venvs/lab-gpu`) | `PASS` | Python `3.12.16`, `torch 2.11.0+cu128` (`cuda: True` on RTX 4080 SUPER + RTX 5070), `transformers 5.25.1`, `peft 0.22.0`, `accelerate 1.16.0`, `datasets 5.2.0`; `lab/tests/` `32/32` pass under venv |
| Lab unit/negative/boundary suite (`lab/tests/`) | `PASS` | `python3 -m unittest discover -s tests -v`: 32/32 OK in GPU venv (31/32 + 1 torch-skipped in system Python 3.10) |
| M5–M11 live coding adaptation / WSP / operator / confirmatory holdout runs | `NOT RUN` | Ready after constructing non-pilot independent coding tasks + sealed holdout manifest |

## 3. Results including negatives and baseline observations

- **Positive integration & scaling verification:** Malyutka `0.11.0` + `bwrap 0.6.1` + `MALA-01 v0.1.0` + local Ollama `0.40.18` + `experience/1` ingestion ran cleanly end-to-end across **69 live episodes** (5 pre-reboot CPU + 16 large-model GPU + 48 small-model GPU). On the 16-episode small-model scaling curve (`100% GPU`), operational pass scaled monotonically from `qwen3.5:0.8b` (`0/16`) → `qwen3.5:2b` (`6/16`, `12/16` functional, `5/8` 2-repeat reach) → `qwen3.5:4b` (`16/16`, faster and fewer tokens than `2b`).
- **Negative & diagnostic baseline observations (retained):**
  - **`qwen3.5:2b` halting gap:** 6 of 12 functionally passing episodes (`50%`) failed operationally as `step_budget_or_repeat_halt_correct_patch` — the model wrote the exact 24/24-passing fix and then looped into the repeat-limit/step-budget halt instead of finishing. This makes `qwen3.5:2b` the primary non-ceiling student for M2 stopping/decoding controls and M8 repeated-action detection.
  - **Cross-scale Qwen3.5 XML tool-call HTTP 500:** `qwen3.5:9b-vram-fit` (1/4) and `qwen3.5:0.8b` (2/16) emitted malformed tool-call XML (`element <function> closed by </parameter>`), triggering Ollama HTTP 500; MALA-01 + `experience/1` cleanly failed closed and excluded all 3 traces (`ineligible:infrastructure_error`).
  - `nemotron-3-nano:4b-bf16` (pre-reboot smoke run) returned empty assistant `content` (`""`) and zero tool calls on `clamp-101` (passing 10/24 oracle cases solely from the unedited buggy fixture), demonstrating why functional/operational verification and thinking-mode decoding controls (M2) are mandatory.
- **M2 decoding baseline breakthrough (no weight edits):** On `qwen3.5:2b`, lowering temperature (`1.0 → 0.2`) and removing `presence_penalty` (`1.5 → 0.0`) with thinking ON (**Arm B1**) lifted operational pass rate from `37.5% → 87.5%` (`+50pp`, exact `p = 0.031`, `-42%` wall time), while thinking OFF at `t=0.2` (**Arm B3**) established a fast Pareto point (`62.5%`, `44.0s`, `8,358` exact completion tokens). Portfolio empirical reach hit `8/8` (`100%`). On `nemotron-3-nano:4b-bf16`, `reasoning_effort="none"` completely eliminated `empty_assistant_reply` (`3/4` op. pass).
- **M4 reduced-budget OPSD math study (honest null held-out result retained):** On `Qwen/Qwen3-1.7B` (`bf16`, dual-GPU RTX 4080 SUPER + RTX 5070), exact full-vocab OPSD with pointwise clipping (`tau=1.0`) and a bit-exact frozen teacher converged cleanly (`KL 0.0562 → 0.0226`), preserved native reasoning length (`446` tok vs SFT's collapse to `135` tok), and avoided SFT's wider variance, **but did NOT beat Base on held-out MATH-500 Levels 3–5 at this reduced 48-step / 512-token non-thinking budget** (Base `7/24`, OPSD `6/24`, SFT `5/24`; `14–16/24` outputs truncated at 512 tokens).

## 4. Claim status

- **Supported:** MALA-01 v0.1.0 harness integrity across **121 live episodes** (including fail-closed exclusion of 3 provider HTTP 500 XML errors); M2 decoding controls recover `+50pp` operational accuracy on `qwen3.5:2b` (`p=0.031` exploratory) and resolve `nemotron-3-nano:4b`'s empty-reply defect without weight edits; exact PyTorch GPU OPSD full-vocab forward KL + pointwise clipping + frozen teacher parity (`32/32` unit tests + live dual-GPU run).
- **Null / not yet replicated at full budget:** Reduced-budget 48-step / 512-token non-thinking LoRA OPSD on `Qwen3-1.7B` MATH-500 Levels 3–5 did not produce a held-out accuracy gain over Base (`6/24` vs `7/24`); full-budget Zhao et al. Table 2 replication (`≥1024–16k` tokens, larger train set) remains untested.
- **Not yet tested:** Hypotheses H1–H3 in `SPEC-012` on independent non-pilot coding tasks; SDPO/OPD/WSP/operator/HyperThink empirical gains; break-even amortization; confirmatory sealed holdout.
- **Explicitly rejected as unsupported:** Any claim that Gemini 4 Neon uses OPSD, WSP, HyperThink, or weight-space micromachines.

## 5. Security/provenance audit and limitations

- `src/` (Nim authority kernel, policy, journal, latch, sandbox, approvals) is untouched.
- Frozen MALA-01 v0.1.0 files retain bit-exact SHA-256 checksums.
- All live runs used loopback-only Ollama (`local_no_forwarding: true`), read-only bubblewrap verification, separate state/workspace directories outside the repo, and zero external teacher or network calls.
- Current CLI does not expose exact sampled token IDs, logprobs, or RNG seeds (`token_capture_mode: "unavailable_from_cli"`).

## 6. Next smallest falsifiable experiment & operator actions required

1. **M4 scaled-budget follow-up (if pursuing math replication):** Re-run [run_m4_math_repro.py](training/opsd/run_m4_math_repro.py) with `--eval-max-tokens 1536 --gen-max-tokens 1024 --n-train 128` (and batched rollout generation) to eliminate the 512-token truncation bottleneck (`14–16/24` truncated) and test whether OPSD separates positively from Base and SFT at adequate budget.
2. **Independent non-pilot coding benchmark & sealed holdout (M2/M3 → M5/M8 gate):** Because `qwen3.5:2b` Arm B1 already reaches `87.5%` on the 8 synthetic pilot tasks, build a larger independent coding task suite + freeze a SHA-256 sealed holdout manifest (`lab/evaluation/holdout.py`) before running M5 SDPO/hindsight or M8 operator ablations.
3. **M8 deterministic operator ablation on `qwen3.5:0.8b` / `2b`:** Test whether harness-side repeated-action detection (`RepeatedActionDetector`) or structured XML/tool-call validation improves `0.8b` (`0/16`) and recovers the remaining `1/16` `halt_correct_patch` failure on `2b` Arm B1.
