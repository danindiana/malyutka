# SPEC-012 — External adaptive learning laboratory

**Protocol:** MALA-01 v0.1.0 · 2026-12-02 · frozen pilot specification (before live data collection)

**Status:** baseline runner prototype; no empirical model result yet. This is an additive proposal, not an implemented Nim kernel feature.

## 1. Question and hypotheses

Can a small local agent improve its teacher-free, verified coding performance by acquiring reusable reasoning policies from experience? Distinguish (i) recovery of existing ability through decoding/control, (ii) policy acquisition through training, and (iii) compilation into reusable computational operators. Do not infer new knowledge or causal credit from accuracy or teacher disagreement alone.

H1: privileged-feedback distillation improves verified task completion at matched inference limits relative to the best development-selected unmodified student. H2: a bounded weight edit or operator improves efficiency beyond matched decoding and external-control baselines. H3 (later): a destination selector yields lower lifecycle cost at non-inferior task success compared with fixed-destination policies. These are hypotheses, not outcomes.

## 2. Authority boundary

The laboratory is an operator-run, offline companion. Do not modify the Nim kernel, policy, approvals, journal, capability registry, sandbox, latch or system prompt for training. No training or weight-writing tools are exposed to the agent. Never use an unconfined-host waiver, approval bypass, network tools or MCP in the experiment. Model output and teacher proposals are untrusted data. Keep checkpoints, verifier, hidden test inputs, task manifests, journal and candidate registry outside the workspace. External teacher access is disabled in the pilot; later external disclosures require operator approval and secret screening. Do not send raw sessions automatically. Operator-selected inference server must be genuinely local, with no upstream forwarding. Do not allow automatic promotion. Use immutable checkpoint hashes and an independent, explicitly authorized deployment operation.

## 3. Stage 0 / M8.1: runnable baseline pilot

Use Malyutka 0.10.0-compatible CLI and `trajectory/1` export. One run per clean workspace; no resume, memory, skills, teacher, or network. The pilot uses four Python task families: bounds/edge cases, parser validation, aggregation and multi-file dependency repair. Tasks specify their contract and one illustrative example; oracle cases are generated outside the workspace. The agent can read/write workspace files and use confined shell. Evaluation executes only the candidate API, inside an independent fail-closed bubblewrap verifier with read-only workspace, no network and bounded subprocess resources. The oracle computes expected outputs outside the sandbox; test inputs are supplied through stdin. Candidate output is data, not a test verdict. No model-generated code executes on the host. Hidden test inputs are not an adversarially secret benchmark if the operator exposes seeds or run records; this is a pilot, not a leakage-proof proof of general intelligence.

Primary pilot endpoint: operational pass = all oracle cases correct AND agent exit 0 AND exactly one valid matching trajectory with answered status and zero unresolved actions. Functional pass (oracle only), agent completion, denial counts, unresolved actions, estimated transcript tokens, run wall time and verification wall time are separately recorded. Estimated transcript tokens are not actual sampled tokens. Provider errors, timeouts, verifier failures and invalid exports are classified, retained and never promoted to successes; report both all-attempt rate and evaluable-only rate. A failed test is not proof of the cause of failure. Do not confuse journal `completed` with task success.

Pilot matrix: Qwen3.5-0.8B, 2B and 4B control; optional Qwen3-1.7B for published OPSD replication. Use identical fixture seeds and repetitions, fixed tool permissions, 16 max agent steps, 30 s shell timeout, 120 s provider timeout, zero provider retries, 600 s overall wall limit, 32768 context window. These are proposed defaults, not a claim of model compatibility. Record exact model artifact revision, serving template, quantization, backend version and inference parameters in operator-provided profiles. The current CLI cannot enforce generation seed or a token budget; use pinned backend configurations and report those limits separately. Fixture seeds are not inference RNG seeds. No claims of equal tokens or deterministic model sampling until the backend records them.

Use independent development seeds for tuning. Before confirmatory experiments, freeze a separate task manifest, hidden seeds, baseline configuration and analysis script by hash; holdout must remain inaccessible to teacher, student and intervention authors. The supplied pilot tasks share templates and are not adequate evidence of transfer to unseen task families or repositories. A public task generator also permits benchmark-specific overfitting. Later add independently authored held-out families and real repository tasks. Pilot results are descriptive only; no significance claims or promotion decisions.

## 4. Later experimental arms (not implemented in this package)

| Arm | Intervention | Identifying control |
|---|---|---|
| A | Frozen base | fixed model/checkpoint and harness |
| B | Development-selected inference policy | matched step, token and wall limits; thinking on/off, stopping, sampling |
| C | Harness-side procedure or memory | equal information availability; external computation cost |
| D | SFT on verified demonstrations | same examples, teacher and data split |
| E | OPSD | privileged reference, student-generated prefixes, frozen initial teacher, full-vocabulary forward KL with published clipping |
| F | SDPO | privileged environmental feedback, turn-local causal chronology |
| G | Larger-teacher OPD | teacher can score compatible student prefixes; vocabulary/tokenizer alignment checked |
| H | Direct WSP edit | norm/size-matched random and sham edits, decode controls, rollback |
| I | Micromachine / compiled operator | external implementation with matched inputs and compute, gate-off and sham ablations |
| J | HyperThink | fixed adapter and random/routed adapter controls; include generation cost |

Do not label teacher text feedback as full-vocabulary OPD: API access to output text/top-k probabilities is insufficient to compute exact full-vocabulary KL on arbitrary student prefixes. Use an accessible open-weight teacher or explicitly label alternative objectives. Do not use answer leakage as a training signal at inference. Preserve actual chat template, tokenizer and tool observations; for training apply loss only to student-generated target positions, not injected feedback, environment output or system text. A transcript is not an exact replay state: later capture workspace snapshots, tool-call IDs, prefix, model revision, RNG configuration and remaining budget. The export contains messages and correlated journal actions, not logits, hidden activations, exact sampled token IDs or full environment snapshots.

## 5. Causal experiment design (later, preregister before running)

For a reproducible decision state s, compare a student-chosen action a with proposed alternative a' from identical workspace/prefix/permissions/model/budget. Execute each with the same continuation policy, multiple independently controlled seeds where available, score independent terminal outcomes and cost. Estimate delta(s,a') = E[R | do(a')] - E[R | do(a)]. Use paired trials and cluster by underlying task; log both branches and all rejected proposals. This is intervention value, not proof individual tokens caused failure. Avoid choosing a branch using its held-out outcome. To assess installed guard benefit compare against the student's actual action policy, not a fixed inferior alternative. Run episode-level randomized evaluation as the primary causal test of the deployed mechanism. Keep teacher off at test time unless explicitly scoring escalation. Match information and compute budgets; any privileged data in a test arm invalidates that comparison.

## 6. Promotion / statistical gate (future, not implemented)

Separate development from untouched evaluation. Freeze one candidate per confirmatory contrast, use paired task-level success differences with uncertainty via cluster bootstrap or paired permutation, and predefine sample size/power from pilot variance before accessing holdout. One primary contrast: candidate versus tuned base at fixed inference budget. Secondary contrasts exploratory or multiplicity-adjusted. Report transfer to unseen families, functional and operational pass, actual tokens, wall time, energy where measured, teacher calls, cost, failures and retained capabilities. Reject any policy/sandbox invariant violation; run existing Nim adversarial suites plus model-facing security challenges. Provisional non-inferiority margin of 2 percentage points for unrelated capability, subject to explicit preregistration and power assessment. No automatic promotion based on pilot. Preserve baseline checkpoint and test reversible edits. Evaluate over all tasks attempted, not just solved ones.

## 7. Destination selection and economics

Compare context/memory, deterministic code, persistent parameters, task-conditioned adapters and internal operators. Measure marginal benefit against the actual student choice, including training, proposal rejection, verification and inference costs. For equal success probability and cost difference c0-c1>0, break-even N > (teacher+adaptation+validation)/(c0-c1). For unequal success, compare expected net utility or cost per independently verified success including failures. No claim of amortization without measured recurrence and lifetime cost. An external function is not a neural implant. Hardware compilation is a future independent experiment.

## 8. Source lineage

- Zhao et al., *Self-Distilled Reasoner*, ICML 2026, supplied paper; https://proceedings.mlr.press/v306/zhao26be.html ; https://github.com/siyan-zhao/OPSD
- Hübotter et al., *Reinforcement Learning via Self-Distillation*; https://arxiv.org/abs/2601.20802
- *Sparks of Weight-Space Programming*; https://rikiyat.github.io/blog/weight-space-programming/
- *HyperThink*; https://arxiv.org/abs/2610.03039
- *Weight-Space Micromachines*; https://papail.io/papers/wsm/
- *Steering Out of the Loop* (decoding control); https://arxiv.org/abs/2611.38097
- Malyutka source: https://github.com/danindiana/malyutka/blob/main/src/malyutka/trajectory.nim ; https://github.com/danindiana/malyutka/blob/main/src/malyutka.nim ; https://github.com/danindiana/malyutka/blob/main/todo/NON-GOALS.md

The attached OPSD paper establishes results on mathematical Qwen models, not coding agents. The other approaches are motivating references from the research discussion; this package does not reproduce their results or establish novelty. Freeze refers to this protocol version, not a preregistration service or an inaccessible benchmark. Any change after live results must be versioned and logged.
