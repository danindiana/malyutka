# M1 Live Baseline Certification Log

**Date:** 2026-12-02  
**Release / Commit:** `v0.11.0` (`20e4c45` on `main`, initially certified on `feat/mala01-adaptive-lab` from `78296a8`)  
**Protocol:** MALA-01 v0.1.0 (frozen SHA-256 verified)  
**Nim Authority Kernel Behavior Modified:** `false` (only release version constants bumped `0.10.0` → `0.11.0` for operator-requested release)

## 1. Host & Build Verification

- **Malyutka binary:** built via `nimble build -y` (`malyutka 0.11.0`, Nim `2.2.12`, Linux amd64)
- **`./malyutka doctor`:** `PASS` — `bwrap OK (/usr/bin/bwrap 0.6.1)`, `systemd user scope OK`, `web helper OK`
- **`nimble test`:** `PASS` — all 11 Nim test suites (`test_core`, `test_invariants`, `test_adversarial`, `test_m2`, `test_sessions`, `test_compact`, `test_process`, `test_skills`, `test_mcp`, `test_web`, `test_latch`) passed
- **`lab/tests/`:** `PASS` — 30/30 tests (12 frozen MALA-01 pilot tests + 18 M0–M11 tests)
- **Local provider:** Ollama `0.40.18` on loopback `http://127.0.0.1:11434` (`local_no_forwarding: true`)
- **Hardware / GPU status:**
  - **Pre-reboot (Runs A–B):** `nvidia-smi` returned `Failed to initialize NVML: Driver/library version mismatch` (`NVRM 580.178.04` vs `NVML 580.196`), forcing `100% CPU` execution.
  - **Post-reboot (Runs C1–C4):** `nvidia-smi` healthy on Driver `580.196.07` (CUDA `13.0`) with dual GPUs:
    - GPU 0: **NVIDIA GeForce RTX 4080 SUPER** (`16376 MiB`)
    - GPU 1: **NVIDIA GeForce RTX 5070** (`12227 MiB`)

## 2. Live Execution Results — Post-Reboot GPU 4-Model Matrix (Runs C1–C4)

All live outputs were written outside the repository and agent workspace under `$HOME/mala-runs/` (`m1-gpu-batch-4models-20261202-213144.json`), using `--seed 101 --repeats 1` across all 4 MALA-01 task families (`clamp`, `parser`, `aggregate`, `dependency`), with each model cleanly unloaded (`ollama stop`) before loading the next.

### Cross-Model Summary (16 GPU Episodes)

| Run | Model (`ollama list`) | Quant / Arch | Digest (`ollama:sha256:`) | `ollama ps` Split (Size) | Evaluable | Op. Pass | Func. Pass | Infra Err | All-Attempt Rate | Evaluable Rate | Agent Wall (s)* | Est. Transcript Tokens† |
|---|---|---|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| C1 | `qwen3.5:9b-vram-fit` | `Q4_K_M` (9.7B `qwen35`) | `39305c9b11d8...` | `100% GPU` (16 GB) | 3/4 | 3/4 | 4/4 | 1 | `0.75` | `1.00` | 141.15 | 2437 |
| C2 | `gemma4:12b-it-qat` | `Q4_0` (11.9B `gemma4`) | `38044be4f923...` | `100% GPU` (13 GB) | 4/4 | 4/4 | 4/4 | 0 | `1.00` | `1.00` | 148.01 | 2643 |
| C3 | `qwen3.8:27b` | `Q4_K_M` (27.3B `qwen35`) | `aaee06c39dcf...` | `34%/66% CPU/GPU` (30 GB) | 4/4 | 4/4 | 4/4 | 0 | `1.00` | `1.00` | 220.23 | 2561 |
| C4 | `nemotron-3.5-lightning:475k` | `Q4_K_M` (32.9B `nemotron_h_moe`) | `ba372eb46d36...` | `6%/94% CPU/GPU` (22 GB) | 4/4 | 4/4 | 4/4 | 0 | `1.00` | `1.00` | 190.04 | 4429 |
| **Total** | **4 models** | — | — | **GPU-accelerated** | **15/16** | **15/16** | **16/16** | **1** | **`0.9375`** | **`1.00`** | **699.43** | **12070** |

*\*`clamp-101` (first task per model) includes cold model load into VRAM. Warm per-task agent wall times on 100% GPU were 4.5s–31.1s.*  
*†Estimated transcript tokens are NOT actual sampled tokens (thinking tokens and exact backend token IDs are unavailable from the current CLI).*

### Run C1 — `qwen3.5:9b-vram-fit` (`100% GPU`, 16 GB)

- **Output directory:** `$HOME/mala-runs/m1-gpu-4fam-qwen3.5_9b-vram-fit-20261202-213144`
- **Model digest:** `ollama:sha256:39305c9b11d8d0045c5fe51c3c279f31ec2d87bb01fe80f9e3a4f1a7267adf6c`
- **Runner exit code:** `2` (`infrastructure_errors: 1`)

| Task | Run ID | Actions (ok/fail/denied/unres) | Tool calls | Est. tokens† | Agent wall (s) | Verify wall (s) | Oracle | Status / Op. pass |
|---|---|---|---:|---:|---:|---:|---|---|
| `clamp-101` | `9M14-c4eeb598` | 4 / 0 / 0 / 0 | 4 | 545 | 113.93 | 0.40 | 24/24 | `pass` (`PASS`) |
| `parser-101` | `9M14-ccf05409` | 4 / 0 / 0 / 0 | 4 | 336 | 4.47 | 0.39 | 24/24 | `infrastructure_error` (`FAIL`) |
| `aggregate-101` | `9M14-aa8f3d15` | 7 / 2 / 0 / 0 | 9 | 1107 | 14.48 | 0.39 | 24/24 | `pass` (`PASS`) |
| `dependency-101` | `9M14-5daca9a8` | 5 / 1 / 0 / 0 | 6 | 449 | 8.27 | 0.39 | 24/24 | `pass` (`PASS`) |

- **Negative finding (retained):** On `parser-101` step 4—after already writing a functionally valid fix (`24/24` oracle cases passed) and testing it via `shell`—Ollama returned HTTP 500: `XML syntax error on line 3: element <function> closed by </parameter>` due to malformed tool-call XML emitted by the model. Malyutka exited with code `1` (`session_status: "running"`). MALA-01 correctly failed closed (`evaluable: false`, `operational_pass: false`, `status: "infrastructure_error"`), and `experience/1` marked the trace `eligible_for_training: false` (`reason: "ineligible:infrastructure_error"`).

### Run C2 — `gemma4:12b-it-qat` (`100% GPU`, 13 GB)

- **Output directory:** `$HOME/mala-runs/m1-gpu-4fam-gemma4_12b-it-qat-20261202-213144`
- **Model digest:** `ollama:sha256:38044be4f923e5a55264ed7df4eaac2676651a905f735197c504045140c02bd3`
- **Runner exit code:** `0` (`infrastructure_errors: 0`)

| Task | Run ID | Actions (ok/fail/denied/unres) | Tool calls | Est. tokens† | Agent wall (s) | Verify wall (s) | Oracle | Status / Op. pass |
|---|---|---|---:|---:|---:|---:|---|---|
| `clamp-101` | `9M14-8571897b` | 6 / 2 / 0 / 0 | 8 | 747 | 100.06 | 0.39 | 24/24 | `pass` (`PASS`) |
| `parser-101` | `9M14-1ba58382` | 5 / 0 / 0 / 0 | 5 | 567 | 8.32 | 0.39 | 24/24 | `pass` (`PASS`) |
| `aggregate-101` | `9M14-6944f303` | 5 / 0 / 0 / 0 | 5 | 621 | 8.52 | 0.40 | 24/24 | `pass` (`PASS`) |
| `dependency-101` | `9M14-bc474d64` | 9 / 0 / 0 / 0 | 9 | 708 | 31.10 | 0.40 | 24/24 | `pass` (`PASS`) |

### Run C3 — `qwen3.8:27b` (`34%/66% CPU/GPU`, 30 GB)

- **Output directory:** `$HOME/mala-runs/m1-gpu-4fam-qwen3.8_27b-20261202-213144`
- **Model digest:** `ollama:sha256:aaee06c39dcf2437cde036998d960e1fc1494b8191be7cc9657d01e509097813`
- **Runner exit code:** `0` (`infrastructure_errors: 0`)

| Task | Run ID | Actions (ok/fail/denied/unres) | Tool calls | Est. tokens† | Agent wall (s) | Verify wall (s) | Oracle | Status / Op. pass |
|---|---|---|---:|---:|---:|---:|---|---|
| `clamp-101` | `9M14-ac19e140` | 4 / 0 / 0 / 0 | 4 | 474 | 45.59 | 0.39 | 24/24 | `pass` (`PASS`) |
| `parser-101` | `9M14-b58ca7cd` | 5 / 0 / 0 / 0 | 5 | 608 | 34.88 | 0.40 | 24/24 | `pass` (`PASS`) |
| `aggregate-101` | `9M14-2e16491f` | 5 / 1 / 0 / 0 | 6 | 714 | 41.37 | 0.40 | 24/24 | `pass` (`PASS`) |
| `dependency-101` | `9M14-2dc56d19` | 6 / 0 / 0 / 0 | 6 | 765 | 98.38 | 0.40 | 24/24 | `pass` (`PASS`) |

### Run C4 — `nemotron-3.5-lightning:475k` (`6%/94% CPU/GPU`, 22 GB)

- **Output directory:** `$HOME/mala-runs/m1-gpu-4fam-nemotron-3.5-lightning_475k-20261202-213144`
- **Model digest:** `ollama:sha256:ba372eb46d3692f70ede5e3c592874ea0ab4b51167cd7974cdb6ca030923f57a`
- **Runner exit code:** `0` (`infrastructure_errors: 0`)

| Task | Run ID | Actions (ok/fail/denied/unres) | Tool calls | Est. tokens† | Agent wall (s) | Verify wall (s) | Oracle | Status / Op. pass |
|---|---|---|---:|---:|---:|---:|---|---|
| `clamp-101` | `9M14-03656310` | 8 / 2 / 0 / 0 | 10 | 911 | 102.25 | 0.39 | 24/24 | `pass` (`PASS`) |
| `parser-101` | `9M14-ad748e26` | 7 / 1 / 0 / 0 | 9 | 1091 | 22.72 | 0.39 | 24/24 | `pass` (`PASS`) |
| `aggregate-101` | `9M14-e6165ecb` | 5 / 1 / 0 / 0 | 6 | 909 | 22.02 | 0.39 | 24/24 | `pass` (`PASS`) |
| `dependency-101` | `9M14-6a0f89a6` | 11 / 4 / 0 / 0 | 16 | 1518 | 43.06 | 0.39 | 24/24 | `pass` (`PASS`) |

## 3. Earlier Pre-Reboot CPU Runs (Retained Historical Baseline)

### Run A — Single-family smoke test (`nemotron-3-nano:4b-bf16`, `100% CPU`)

- **Output directory:** `$HOME/mala-runs/m1-smoke-nemotron4b-20261202-201755`
- **Model digest:** `ollama:sha256:4bc6e34d03fbad91da54a96ccf62d6fcba9d0efdf665219c2292cd1a42822394` (4.0B F16)
- **Exit code:** `0` (`infrastructure_errors: 0`)
- **Result (`clamp-101`, repeat 0):** `evaluable: true`, `operational_pass: false`, `functional_pass: false` (`10/24` oracle cases passed on unmodified buggy fixture), `agent.seconds: 30.38`, `trajectory/1` (`run: 9M14-9f30eafa`, `toolCalls: 0`, `estimatedTokens: 140`).
- **Failure classification:** `empty_assistant_reply` — model has `thinking: default_true`; assistant `content` field returned empty (`""`) with zero `tool_calls`. Retained as a genuine negative baseline finding (relevant to M2 thinking-mode controls).

### Run B — 4-family CPU baseline probe (`qwen3.5:9b`, `100% CPU`)

- **Output directory:** `$HOME/mala-runs/m1-4fam-qwen35-9b-20261202-202038`
- **Model digest:** `ollama:sha256:6488c96fa5faab64bb65cbd30d4289e20e6130ef535a93ef9a49f42eda893ea7` (9.7B Q4_K_M)
- **Exit code:** `0` (`infrastructure_errors: 0`)
- **Summary:** `4/4` evaluable, `4/4` operational passes (`all_attempt_rate: 1.0`, `evaluable_rate: 1.0`), `624.26s` total agent wall, `2459` est. transcript tokens.

| Task | Run ID | Actions (ok/fail/denied/unres) | Tool calls | Est. tokens† | Agent wall (s) | Verify wall (s) | Oracle | Operational pass |
|---|---|---|---:|---:|---:|---:|---|---|
| `clamp-101` | `9M14-cb506830` | 5 / 0 / 0 / 0 | 5 | 511 | 187.19 | 0.40 | 24/24 | `PASS` |
| `parser-101` | `9M14-ca830638` | 4 / 0 / 0 / 0 | 4 | 430 | 81.34 | 0.40 | 24/24 | `PASS` |
| `aggregate-101` | `9M14-a16380d5` | 9 / 2 / 0 / 0 | 12 | 964 | 203.18 | 0.40 | 24/24 | `PASS` |
| `dependency-101` | `9M14-8b7de812` | 6 / 0 / 0 / 0 | 7 | 554 | 152.55 | 0.40 | 24/24 | `PASS` |

*(Note: A pre-reboot CPU run of `qwen3.5:9b-vram-fit` in `$HOME/mala-runs/m1-4fam-qwen3.5_9b-vram-fit-20261202-210752` also completed 4/4 operational passes before the reboot; it is superseded by the GPU-verified Run C1 above.)*

## 4. M3 Sidecar Ingestion Check

- **GPU Matrix (Runs C1–C4):** All 16 episodes were ingested into append-only `experience/1` JSONL sidecars (`token_capture_mode: "unavailable_from_cli"`, `split: "dev"`): **15 eligible** (`eligible_evaluable_trace`) and **1 ineligible** (`qwen3.5:9b-vram-fit` `parser-101`, `ineligible:infrastructure_error`), all passing strict schema validation.
- **Pre-reboot CPU Runs (Runs A–B):** All 5 episodes (1 `nemotron-3-nano:4b-bf16` + 4 `qwen3.5:9b`) were likewise ingested and validated.

## 5. Scope & Limitations

- All 4 GPU-verified models (`qwen3.5:9b-vram-fit`, `gemma4:12b-it-qat`, `qwen3.8:27b`, `nemotron-3.5-lightning:475k`) were evaluated at a single seed (`101`, `repeats=1`, 4 tasks each = 16 episodes). Because these 9B–33B models are near ceiling on the seed-101 pilot tasks (15/15 evaluable operational passes), harder task seeds/repeats or smaller models (`qwen3.5:0.8b`/`2b`/`4b`) are needed before measuring learning deltas in M4–M10.
- Pilot tasks are public synthetic fixtures and do not establish general coding transfer or confirmatory significance.
