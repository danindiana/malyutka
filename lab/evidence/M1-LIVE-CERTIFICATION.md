# M1 Live Baseline Certification Log

**Date:** 2026-12-02  
**Branch:** `feat/mala01-adaptive-lab` (branched from `main` @ `78296a8`, `v0.10.0`)  
**Protocol:** MALA-01 v0.1.0 (frozen SHA-256 verified)  
**Nim Authority Kernel Modified:** `false` (`git diff main -- src/` empty)

## 1. Host & Build Verification

- **Malyutka binary:** built via `nimble build -y` (`malyutka 0.10.0`, Nim `2.2.12`, Linux amd64)
- **`./malyutka doctor`:** `PASS` — `bwrap OK (/usr/bin/bwrap 0.6.1)`, `systemd user scope OK`, `web helper OK`
- **`nimble test`:** `PASS` — all 11 Nim test suites (`test_core`, `test_invariants`, `test_adversarial`, `test_m2`, `test_sessions`, `test_compact`, `test_process`, `test_skills`, `test_mcp`, `test_web`, `test_latch`) passed
- **`lab/tests/test_pilot.py`:** `PASS` — 12/12 frozen MALA-01 unit tests passed
- **Local provider:** Ollama `0.40.18` on loopback `http://127.0.0.1:11434` (`local_no_forwarding: true`)
- **Hardware / GPU observation (BLOCKER for GPU training until reboot):**
  - PCI GPUs present: NVIDIA Device `2702` and NVIDIA Device `2f04`
  - `nvidia-smi` returned `Failed to initialize NVML: Driver/library version mismatch` (loaded kernel module `NVRM 580.178.04` vs userspace `NVML 580.196`)
  - Consequently, `ollama ps` confirmed newly loaded models (`nemotron-3-nano:4b-bf16`, `qwen3.5:9b`) executed on `100% CPU` during this certification run.

## 2. Live Execution Results

All live outputs were written outside the repository and agent workspace under `$HOME/mala-runs/`.

### Run A — Single-family smoke test (`nemotron-3-nano:4b-bf16`)

- **Output directory:** `$HOME/mala-runs/m1-smoke-nemotron4b-20261202-201755`
- **Model digest:** `ollama:sha256:4bc6e34d03fbad91da54a96ccf62d6fcba9d0efdf665219c2292cd1a42822394` (4.0B F16)
- **Exit code:** `0` (`infrastructure_errors: 0`)
- **Result (`clamp-101`, repeat 0):**
  - `evaluable: true`, `operational_pass: false`, `functional_pass: false` (`10/24` oracle cases passed on unmodified buggy fixture)
  - `agent.code: 0`, `agent.seconds: 30.38`, `verification.seconds: 0.40`
  - `trajectory/1` (`run: 9M14-9f30eafa`): `messages: 3`, `toolCalls: 0`, `actions: 0`, `unresolved: 0`, `estimatedTokens: 140`
  - **Failure classification:** `empty_assistant_reply` — model has `thinking: default_true`; assistant `content` field returned empty (`""`) with zero `tool_calls`, which Malyutka's OpenAI-compatible parser interprets as `makFinal(text="")`. Retained as a genuine negative baseline finding (relevant to M2 thinking-mode controls).

### Run B — 4-family live baseline probe (`qwen3.5:9b`)

- **Output directory:** `$HOME/mala-runs/m1-4fam-qwen35-9b-20261202-202038`
- **Model digest:** `ollama:sha256:6488c96fa5faab64bb65cbd30d4289e20e6130ef535a93ef9a49f42eda893ea7` (9.7B Q4_K_M)
- **Exit code:** `0` (`infrastructure_errors: 0`)
- **Summary:** `4/4` evaluable, `4/4` operational passes (`all_attempt_rate: 1.0`, `evaluable_rate: 1.0`), `4/4` functional passes, `0` unresolved actions, `0` denied actions.

| Task | Run ID | Actions (ok/fail/denied/unres) | Tool calls | Est. transcript tokens* | Agent wall (s) | Verify wall (s) | Oracle | Operational pass |
|---|---|---|---:|---:|---:|---:|---|---|
| `clamp-101` | `9M14-cb506830` | 5 / 0 / 0 / 0 | 5 | 511 | 187.19 | 0.40 | 24/24 | `PASS` |
| `parser-101` | `9M14-ca830638` | 4 / 0 / 0 / 0 | 4 | 430 | 81.34 | 0.40 | 24/24 | `PASS` |
| `aggregate-101` | `9M14-a16380d5` | 9 / 2 / 0 / 0 | 12 | 964 | 203.18 | 0.40 | 24/24 | `PASS` |
| `dependency-101` | `9M14-8b7de812` | 6 / 0 / 0 / 0 | 7 | 554 | 152.55 | 0.40 | 24/24 | `PASS` |

*\*Estimated transcript tokens are NOT actual sampled tokens (thinking tokens and exact backend token IDs are unavailable from the current CLI).*

## 3. M3 Sidecar Ingestion Check

All 5 live episodes (1 `nemotron-3-nano:4b-bf16` + 4 `qwen3.5:9b`) were ingested into append-only `experience/1` JSONL sidecars (`token_capture_mode: "unavailable_from_cli"`, `split: "dev"`) and passed strict schema validation.

## 4. Scope & Limitations

- The 4-family probe used a single seed (`101`, `repeats=1`) on already-installed local Ollama models (`nemotron-3-nano:4b-bf16` and `qwen3.5:9b`); the full 16-episode (`--seed 101 --seed 102 --repeats 2`) matrix on `qwen3.5:0.8b`/`2b`/`4b` is `NOT RUN` (those smaller tags are not yet pulled locally, and GPU offload requires resolving the host NVML driver/library mismatch).
- Pilot tasks are public synthetic fixtures and do not establish general coding transfer or confirmatory significance.
