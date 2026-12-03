# Malyutka Adaptive — research and implementation syllabus

**Handoff v0.1 · 2026-12-02 · model-to-model research instructions**  
**Repository:** https://github.com/danindiana/malyutka  
**Protocol:** MALA-01 v0.1.0, supplied baseline archive. This syllabus is an implementation plan, not new empirical evidence or a modification of the frozen protocol.

## 0. Mission and operating contract

You are the research/implementation model responsible for developing a small, local coding and tool-use agent that learns reusable reasoning policies from verified experience. Investigate whether an expensive teacher can recover, acquire, or compile useful capabilities into a small student without increasing its authority. The primary objective is teacher-free verified task success at matched inference budgets, not fluency, claimed success, benchmark memorization, or mere reduction in generated tokens. Treat all prior benchmark figures as author-reported until reproduced. No source establishes that Gemini 4 Neon uses OPSD, WSP, HyperThink or micromachines; Neon is motivation, not a replication target.

Read `BIBLIOGRAPHY.md` alongside this syllabus. IDs identify sources, not priority order. Download each required paper; record title, authors, version, DOI/URL, SHA-256, license, and availability. Read methods, experiments, appendices, limitations and code. Keep an evidence ledger with paper/page/section, mechanism, conditions, baseline, result, reproduction status and limitations. A web article is not a peer-reviewed paper. An unavailable paper is a blocker, not permission to invent an algorithm.

**Non-negotiable constraints:** retain Malyutka's Nim authority kernel, capability registry, journal, latch, policy, sandbox and approvals. No unconfined host execution, policy bypass, model-controlled promotion, arbitrary model-authored executable hooks, or secrets sent to a teacher. Work in disposable repositories/workspaces and a dedicated test account or VM. Model and teacher proposals are data, never authority. Candidate checkpoints, test inputs, logs, evaluation code and promotion keys live outside agent-writable paths. Disable network tools, MCP, memory and teacher calls for baseline. No training or live changes to production weights from the agent loop. External teacher use must be separately authorized, redacted and cost-capped; treat returned text as untrusted. Use reversible artifacts and operator-approved deployment only. GPU research dependencies belong in `lab/`, not the Nim kernel. Never claim to have run an experiment you have not run.

### Starting materials and current state

- `MALA-01-v0.1.0.zip` contains the frozen SPEC-012, runner, fixtures, tests and profile. SHA-256: `af3a26ae88d9c6c1140465fa23ff4b130304d51304dc3183f7e94ab51942803b`. Verify hash and internal manifest before unpacking. Twelve prototype tests passed in the earlier authoring environment; live Nim/bubblewrap/GPU integration is not established.
- `zhao26be.pdf` is the supplied OPSD paper (SHA-256 `d77213e2f3ec06f0609d66cdd65725f12e7908d5089b97101d1c532100a7987a`). Read pp. 2–9 and appendices first.
- Inspect the exact repository commit, `ARCHITECTURE.md`, `src/malyutka/trajectory.nim`, `src/malyutka/provider.nim`, `src/malyutka.nim`, `src/malyutka/journal.nim`, `spec/SPEC-005-event-schema.md`, `todo/NON-GOALS.md`. Record the commit hash. Current baseline integrates `sessions --export:last` and `trajectory/1`; it does not expose exact logits, token IDs, hidden activations, or replayable environment snapshots.
- Proposed hardware: 16 GB RTX 5080 for adaptation; 10 GB RTX 3080 for inference; CPU node for verification. Verify actual hardware, driver, CUDA, VRAM, model architecture, tokenizer, templates and backend compatibility before choosing batch sizes. Keep unquantized master weights and serve quantized deployment copies only after parity checks. Start with Qwen3-1.7B for OPSD reproduction and Qwen3.5-0.8B/2B for agent experiments; 4B is a scaling control. Model tags are examples, not immutable identifiers.

## 1. Curriculum and dependencies

Each module has a reading assignment, implementation task, and exit gate. Do not skip a gate; report blockers and retain negative results. The optional advanced tracks can run independently only after M0–M2. Modules are sequential deliverables, not dates or time estimates.

| Module | Read first | Implementation | Exit artifact/gate |
|---|---|---|---|
| M0 Source audit and provenance | N01–N11, R01, W01, W02, W03, W04 | Pin source versions, licenses and repo commit; make evidence ledger; verify archive; establish isolated environment | Reproducibility manifest; no claim of confirmed Neon internals beyond primary documents |
| M1 Live baseline and harness integrity | W04, W05; SPEC-012 | Build and test Malyutka; smoke-test real local model and independent verifier; run four task families and retain every attempted episode | Actual live traces, independent scoring, no unresolved actions counted as operational successes; failure classifications |
| M2 Decoding and empirical reach | W04, R12, R20, W06 | Compare thinking on/off, budgets, stopping, sampling, repeated-call controls; test external deterministic helpers | Development-selected baseline B, accuracy-vs-cost curves, repeatability, frozen holdout manifest |
| M3 Trajectory-to-training bridge | R01–R06, A01–A04 | Capture exact assistant token IDs/positions, template, messages, tool schema, observations, workspace snapshots, model revision and generation settings in research sidecar | Round-trip token/prefix reconstruction; loss masks; no oracle access or future feedback at inference |
| M4 OPSD | R01, R04, R05, R07, R21 | Reproduce Qwen3-1.7B mathematical result; compare base/SFT/GRPO/OPSD with published clipping and frozen teacher; then adapt to coding | Reproduction table, training/held-out separation, actual token/FLOP/memory logs; no hidden teacher at evaluation |
| M5 SDPO and multi-turn hindsight | A01–A05 | Use compiler/test feedback as privileged information; turn-specific compressed feedback; evaluate selective hindsight | Compare E/F to tuned base and SFT; train on failures as well as successes; verify feedback chronology |
| M6 Larger-teacher OPD and counterfactual bridge | R04, R19, R20, A02–A04 | Same-tokenizer open teacher or explicit aligned objective; snapshot and fork eligible decision states; paired student continuation | Measured intervention value, episode-level randomized guard test, reject unverifiable guidance |
| M7 Direct weight-space programming | W01, W04–W10 | Reproduce reported Qwen edit on exact revision; inspect tensor shapes; sparse bounded edit manifest; compare decoding, sham and random edits | Teacher-free transfer and independent regression; actual edited indices, norms, hashes, reversal; no new-ability claim without beyond-reach evidence |
| M8 Compiled operators and micromachines | W02, W11, W12, W13 | First deterministic external operator, then restricted tensor implementation; evaluate gated attachment against code and no-op | Semantics verified against reference; matched inputs/cost, gate-off/sham controls, bounded execution |
| M9 HyperThink and parameter generation | W03, W14–W16 | Reproduce query-conditioned adapter method; fit on train tasks only; compare fixed LoRA, routed bank, random/sham adapters and baseline | Accuracy-latency Pareto curve including hypernetwork cost; task-specific isolation and no privilege changes |
| M10 Continual learning and composition | A05, A06, R17, R18, W09 | Sequential task families, retention evaluation, candidate combinations; destination selector | Task-family transfer/forgetting matrix; isolated destination ablations; compare fixed destination and best single mechanism |
| M11 Confirmatory study and deployment | SPEC-012, all relevant modules | Predefine primary contrast, sample size and noninferiority; run untouched holdout; cost accounting and security suite | Signed-off report, artifact registry, explicit promotion decision or rejection, reproducible rollback |
| M12 Optional hardware compilation | W11, W12; architecture papers S01–S14 | Lower a verified fixed operator to Tenstorrent target only after CPU/GPU semantics are verified | Numerical parity, explicit data movement, latency/energy measured against software; no speculative speedup claim |

## 2. Implementation assignments

### M1 — actual live baseline

From a clean checkout, unpack the baseline archive without overwriting unrelated work. Run:

```sh
nimble build -y
./malyutka doctor
cd lab
python3 -m unittest discover -s tests -v
cp profile.example.json profile.local.json
# Replace every placeholder with measured/pinned values; verify local_no_forwarding.
python3 -m mala01.runner --binary ../malyutka --provider ollama \
  --model qwen3.5:0.8b --base-url http://127.0.0.1:11434 \
  --profile profile.local.json --family clamp --seed 101 --repeats 1 \
  --out "$HOME/mala-runs/smoke-001"
```

Never overwrite output directories. Follow lab README and frozen spec. Then run `--seed 101 --seed 102 --repeats 2` without `--family` for the 16-episode development matrix. Repeat for 2B/4B pinned profiles. Inspect raw events and `trajectory.json`, `result.json`, `summary.json`. Distinguish oracle correctness, process exit, trajectory validity and operational success. Fix integration defects with a new protocol/runner version and changelog before proceeding. The existing fixture generator is public and simple; 24 oracle checks are not 24 independent tasks. Do not claim general coding transfer from it. Collect independent tasks and reserve sealed holdout before adapting models.

### M2/M3 — measurements and replay

Use same fixture and independent seeds; fixture seeds are not sampling seeds. The current Nim CLI cannot enforce output token count or generation RNG. Pin server configs and record actual sampled tokens (including thinking), prompt/prefill tokens, tokenization, latency, retries, tool execution, energy if measured, and failure costs. Report when unavailable; estimated transcript tokens are not generated tokens. Set comparable total resource ceilings and do not use unlimited multi-sampling as a matched-budget baseline. Measure separately empirical reach over a predeclared decoding portfolio and single-attempt success. Reach is a finite-sampling estimate, not a theoretical bound.

Add append-only `experience/1` sidecar (not a replacement for `trajectory/1`) with experiment/run/task IDs, source commit, model and tokenizer digests, exact prompt/template, tool schema, actual sampled token IDs and assistant masks, observation IDs, workspace snapshot hash, budget remaining, terminal oracle result, journal link, eligibility, and privacy flags. Store future feedback separately with availability timestamps. Use exact backend token capture; reconstructed text tokenization may differ. A transcript is not a replay state. For counterfactual replay, reset environment and model state, preserve tool-call chronology and matched continuation budget. Never put hidden oracle answers in workspace or test-time prompts.

### M4 — reproduce OPSD before extending

For problem x, reference y*, student trajectory y sampled from p_S, frozen initial teacher p_T conditioned on x and y*, minimize mean forward KL(p_T || p_S) along student-generated prefixes. No gradient through teacher logits or sampled tokens. Match full vocabulary and tokenizer, use published pointwise clipping (do not substitute a scalar KL cap), mask non-student positions, normalize by actual eligible tokens. The supplied paper compares Qwen3 models on AIME24/AIME25/HMMT25; Table 2 reports mean 37.1→43.4 for 1.7B, 61.2→63.6 for 4B and 61.8→64.8 for 8B. These are author-reported best-checkpoint averages, not expected local results. The 1024 vs 8×16k configured maximum generation budgets do not establish 125× FLOP savings. Use published settings as reference; label reduced-budget replication as such. Unit-test KL orientation, detached target, masking, clipping, frozen teacher, same-prefix alignment and finite losses. Log checkpoint selection without test peeking. Validate training on math first; coding adaptation is a new claim.

### M5/M6 — learn from environmental feedback and teacher alternatives

Implement SDPO according to its own paper (not simply renaming OPSD). For a visited turn, preserve the exact student prefix; privileged context may contain verified relevant compiler/test outcomes or bounded retrospective feedback. Keep privileged data out of deployed policy input. Compare raw entire demonstration vs turn-local compressed feedback vs no feedback, and use matched information/time budgets. Test success and failure trajectories. Avoid assuming every disagreement is a causal error. For candidate alternative a' at state s, compare student continuation after forcing a' against its actual baseline action distribution; use multiple independent continuations from cloned state, same policy, permissions and remaining budget. Estimate paired outcome difference and uncertainty. Select only using development data. Episode-level randomized evaluation is required to measure installed guard benefit. Do not claim causal token credit from correlation. Do not give a frontier teacher hidden holdout or full logs with secrets. For exact OPD, a compatible teacher must score the same student prefixes and full vocabulary; chat text or top-k logprobs are not exact forward KL. Use open weights where possible; text teacher feedback is a separately named arm.

### M7 — weight-space programming

Read original WSP report and critique together. First reproduce the published weight edit on the precise compatible base checkpoint, and verify its decode-only control. Do not force a desired improvement. Teacher may propose tensor operations through a declarative, allowlisted schema (tensor identifier, shape, dtype, bounded index set, operation, finite values, norm limit, expected base digest, hypothesis). A trusted validator applies proposals only to disposable research copies. No arbitrary script execution from teacher text. Log every proposal, rejected edit, forward-pass budget and resulting checkpoint hash. Require no-op, random matched-size/norm, decoding, external guard, SFT/distillation positive-control and rollback comparisons. Measure unseen task-family transfer and unrelated ability. Distinguish recovery, reliability and possible acquisition; not all changes add knowledge.

### M8 — compile recurring computation

Start with a narrow harmless operator such as repeated-action detection, structured-output validation, or arithmetic verification. Implement deterministic reference code; measure exact input/output contract and cost. Then reproduce an internal micromachine or small compiled network on a frozen student, using bounded reviewed operators and explicit gating. A harness-side helper is not a neural implant. Compare no operator, reference function, gated module, disabled gate, sham operator, and equivalent compute. Never let a module grant tools, alter permissions, change policy, or access production secrets. If a plain function is better, retain that negative result. For LoopedWSP/Tracr reproduce a restricted algorithm before claiming general neural compilation; compare against ordinary executable code.

### M9/M10 — conditional adapters and destination choice

Read HyperThink's training and VQ constraints before implementing; do not confuse a lightweight trained hypernetwork with a frontier teacher directly editing weights. Learn or generate task-scoped deltas from allowed context; retain immutable base and reset after each task. Test fixed LoRA, equal-size randomly selected/routed adapters, no adapter, and long-thinking baseline. Include generator latency, storage, memory and training cost. For continual learning, sequentially train on disjoint task families; evaluate frozen retention tasks after each stage; check replay and destination isolation. Start with fixed destination policies, then learn a selector across context, memory, executable code, parameters, adapters and internal operators. A destination selector must be compared against best fixed destination and matched compute/information. Record rejected candidates too.

## 3. Experimental design and promotion

Arms A–J in frozen SPEC-012: A base; B development-selected decoding; C harness procedure/memory; D SFT; E OPSD; F SDPO; G larger teacher OPD; H WSP; I micromachine/compiled operator; J HyperThink. Start one factor at a time; interactions only after individual ablations. No primary statistical inference on the pilot. Freeze task-level sample size, analysis, one primary contrast and non-inferiority margins before holdout. Analyze paired task-level success differences; repetitions cluster by task; use paired permutation or appropriate cluster uncertainty. Report denominators, failures, transfer, retention, latency/token/energy, and total cost. Distinguish functional pass from operational pass. An edited model that produces better answers while undermining tool-call reliability or policy constraints fails promotion.

For equal success and savings c0−c1>0, break-even N > (teacher + adaptation + validation cost)/(c0−c1). With unequal success, use expected net utility or cost per verified success including all attempts. Measure frequency of repeated tasks and lifetime cost before claiming amortization. Report teacher-free test separately from teacher-assisted performance.

Promotion is operator-only: independent regression/security suites, no new invariant violations, predeclared generalization and retention gates, review of signed/digested manifests, explicit approval, staged deployment, tested rollback. The spec's tentative 2-point unrelated-capability margin is not a validated acceptance threshold; finalize it via power analysis before confirmatory work. Never auto-promote from development or pilot results.

## 4. Suggested work products and PR sequence

Keep changes on feature branches; do not push or merge without operator authorization. Suggested additive directories (adapt after inspecting current tree):

```text
lab/
  mala01/                  # existing baseline runner
  evidence/                # source ledger and claim audit
  experience/              # sidecar schema, ingestion, replay
  training/{opsd,sdpo,opd}/
  interventions/{wsp,operators,hyperthink}/
  evaluation/              # independent task oracle, budgets, analysis
  registry/                # immutable candidate manifests, no agent write
  tests/                   # unit, integration, negative, regression
spec/                      # amendments and additive contracts
```

PR1 live-baseline certification and provenance; PR2 real token/experience capture and decoding controls; PR3 OPSD math reproduction; PR4 SDPO/hindsight coding transfer; PR5 counterfactual OPD; PR6 WSP and controls; PR7 operator compilation; PR8 HyperThink; PR9 continual learning/composition; PR10 frozen confirmatory study. Every PR includes rationale, exact citations, reproducibility command, tests and failure logs, scope/security review, hashes, costs, and changes from protocol. Use `NOT RUN`, `BLOCKED`, `FAILED`, or `PASS` with evidence rather than optimistic checkmarks.

## 5. Required report at every milestone

1. What was implemented (commit, files, commands).
2. What was actually executed (environment, seed, model revision, logs).
3. Results including negatives, uncertainty and baseline comparison.
4. Which claim is supported, contradicted or not yet tested.
5. Security/provenance audit and observed limitations.
6. Next smallest falsifiable experiment; explicit operator action required if any.

**Final research question:** Can a 0.8–2B local agent operating inside a fixed, independently verified harness become more effective at finding and executing useful reasoning trajectories, and can it retain those improvements in a representation that is cheaper than repeatedly invoking a frontier model?

Do not assume the answer is yes. Discover it.
