# SPEC-014 — Self-Improvement Memory (SIM) & Continual Recursive Self-Improvement (CRSI)

**Status:** implemented (external adaptive laboratory Arm C, `lab/interventions/sim/`, Nim kernel unchanged).

**Reference:** Yu et al., *Self-Improvement Memory Enables Continual Recursive Self-Improvement* (arXiv:2611.18856v2, Nov 2026).

## Goals

Enable Continual Recursive Self-Improvement (CRSI) of an executable advisory agent harness around Malyutka's frozen policy models and trusted Nim kernel across:

1. **Cross-dataset continuation** ($M_S = M_T$, $X_S \neq X_T$): carrying an evolved harness $H_S$ and its Self-Improvement Memory $\mathcal{M}_S$ from a source benchmark (e.g., MALA-01) to a target benchmark (e.g., MALA-02) with a compatible interface.
2. **Cross-model continuation** ($M_S \neq M_T$, $X_S = X_T$): carrying $(H_S, \mathcal{M}_S)$ across policy-model families or generations on a fixed benchmark and split.
3. **Shared multi-model harness construction**: sequential CRSI (`S1`) and unified multi-model synthesis (`S2`) over a shared advisory harness.
4. **Controlled four-condition ablations**: evaluating `cold_start` $(H_0, \emptyset)$, `harness_transfer` $(H_S, \emptyset)$, `problem_only` $(H_S, \mathcal{M}_S^c)$, and `full_sim` $(H_S, \mathcal{M}_S)$ from the exact same evolved starting harness $H_S$ under matched round and candidate budgets.

## Non-goals

- No modifications to Malyutka's Nim authority kernel (`src/`), capability registry, policy kernel, write-ahead journal, bubblewrap sandbox, commitment latch, or approvals.
- No modifications to the 7 frozen MALA-01 v0.1.0 baseline files (`lab/evidence/handoff/MALA-01-v0.1.0.SHA256SUMS`).
- No policy-model weight updates (policy weights remain frozen; weight-level methods belong to Arms D–J).
- No fabricated tool calls injected into Malyutka's tool loop: every tool proposal processed by the Nim kernel originates from the local policy model $M$.
- No automatic promotion of evolved harnesses without an explicit operator decision and sealed holdout evaluation.

## Interface

`lab/interventions/sim/`

| Module | Responsibility |
|---|---|
| `memory.py` | `SelfImprovementMemory` (`malyutka-sim/1` JSON store): Eq. 2 entries $m_i = (c_i, [(a_{ij}, o_{ij}, p_{ij})]_j)$, update operator $U(\mathcal{M}_t, e_t)$, deterministic identical-root-cause merging with `aliases`, `carried_from` provenance, four-condition views (`cold_start`, `harness_transfer`, `problem_only`, `full_sim`), and full-record prompt rendering with all 8 Appendix D.2 rules |
| `harness.py` | `HarnessConfig` (versioned, SHA-256 content-addressed, diffable advisory harness), fail-closed authority validator, `ExecutionGatingInterlock` (Cases 0/A/B/C/D, deadlock cap $\le 3$, feasibility-vs-optimality notice, step-budget trigger, head-and-tail tool output truncation), and `LoopbackDecodingProxy` hook builder |
| `optimizer.py` | Proposer–Evaluator–Selector outer loop (Eq. 1 & Eq. 3): pre-evaluation `ChangeManifest`, `OllamaLLMProposer`, `RuleBasedProposer`, two-stage `TwoStageSelector` (pre-execution screening + post-execution selection), `CRSIEngine` (single RSI, 4-condition CRSI comparison, generation chain, `S1`/`S2` shared synthesis, source retention tracking, and Arm C `CandidateRegistry` export) |
| `stats.py` | Paired continuation statistics (Appendix C.4): paired $t$-test & 95% $t$-CI, exact two-sided Wilcoxon signed-rank test (average ranks for ties, $2^n$ sign enumeration), Cohen's $d_z$, and paired summary tables |
| `run_crsi_study.py` | CLI runner for live Malyutka + `bwrap` + local Ollama CRSI studies |

`lab/evaluation/decoding_proxy.py`

- Backwards-compatible `response_hook` parameter on `LoopbackDecodingProxy` supporting bounded proxy-level completion-interlock follow-up calls to the same local loopback policy model.

### Stored SIM Schema (`malyutka-sim/1`, Appendix D.3)

Each run stores SIM in one JSON file outside the agent workspace:

```json
{
  "schema": "malyutka-sim/1",
  "next_id": 10,
  "carried_from": {
    "arm": "<source_run>",
    "domain": "mala01",
    "benchmark": "mala01",
    "policy": "qwen3.5:2b",
    "into": "<target_run>"
  },
  "aliases": { "P6": "P5" },
  "problems": [
    {
      "id": "P5",
      "name": "premature completion without execution verification",
      "opened_round": 2,
      "attempts": [
        {
          "round": 2,
          "sample": "s1",
          "accepted": true,
          "backfilled": false,
          "what": "Enable ExecutionGatingInterlock on terminal errors and unverified writes",
          "rationale": "Model stopped after writing solution.py without running python3 checks",
          "files": "interlock, prompt_sections",
          "predicted": ["parser-101", "dependency-101"],
          "fixed": ["parser-101"],
          "missed": ["dependency-101"],
          "regressed": [],
          "passed": 7,
          "total": 8,
          "score": 87.5,
          "domain": "mala01",
          "benchmark": "mala01",
          "policy": "qwen3.5:2b"
        }
      ]
    }
  ]
}
```

## Invariants

| # | Invariant |
|---|---|
| S1 | **Authority boundary:** Harness patches may modify only bounded advisory settings (decoding parameters within safe limits, system-prompt guidance sections, tool-output head/tail truncation, loop/env advisories, and bounded `ExecutionGatingInterlock` checks). Any patch referencing forbidden CLI flags (`--unconfined-host`, `--approvals:off`, `--web`, `--mcp`), exceeding hard bounds, or overlapping an agent workspace fails closed. |
| S2 | **Evolve / held-out isolation:** `X_evo` and `X_eval` must be strictly disjoint (`assert_split_disjointness`). Only `X_evo` scores, traces, and errors reach Proposer, Selector, $\mathcal{D}_t$, and $\mathcal{M}_t$. Held-out `X_eval` feedback never enters the optimization loop. |
| S3 | **Pre-evaluation prediction audit:** Candidate `predicted` task lists are frozen in the round's change manifest before rollout evaluation and compared deterministically against post-evaluation outcomes to record `fixed`, `missed`, and `regressed`. Accepted attempts remain in SIM even when predictions fail or later edits replace the mechanism. |
| S4 | **Deterministic SIM update & merge:** If no candidate is accepted ($e_t = \emptyset$), $U(\mathcal{M}_t, \emptyset) = \mathcal{M}_t$. Entries with identical normalized root-cause text merge deterministically without dropping any attempt, recording the merged ID in `aliases`. `carry_forward` preserves full source records and provenance. |
| S5 | **Deadlock-free, model-originated interlock:** `ExecutionGatingInterlock` hard-caps consecutive rejections at `max_rejections <= 3`, never fabricates tool calls, and returns only completions generated by the local policy model $M$ for Malyutka's Nim kernel to dispose. |
| S6 | **Fail-closed promotion:** Exporting $(H, \mathcal{M})$ into `CandidateRegistry` produces an immutable SHA-256 `CandidateManifest` (Arm C) with rollback digest equal to seed $H_0$; automatic promotion without operator approval and sealed holdout evaluation always fails closed. |

## Failure modes

| Failure | Behaviour |
|---|---|
| Evolve / held-out task overlap | Refused before optimization begins (`ValueError`) |
| SIM file inside agent workspace or symlink | Refused fail-closed (`ValueError`) |
| Malformed / invalid LLM proposer JSON | Repaired if strictly parseable, otherwise dropped during screening; round continues or keeps $H_t$ |
| Unsafe or out-of-bounds harness patch | Rejected in `validate_harness` / pre-execution screening; zero rollouts spent on rejected candidate |
| Infrastructure / provider / verifier error during rollout | Stays in denominator and scores 0 (Appendix B.3 / MALA-01 fail-closed accounting) |
| Interlock repeatedly triggered by stubborn policy | Hard-capped at `max_rejections <= 3`, then allows completion so the episode never deadlocks |
| Upstream proposer/policy URL not loopback | Refused fail-closed (`ValueError`) |

## Tests and mutants

`lab/tests/test_sim_crsi.py` verifies:

- SIM Eq. 2–3 updates, no-op on empty selection, identical root-cause merging + transitive alias resolution, carry-forward provenance, and exact workspace-disjoint symlink-safe persistence.
- All 4 memory conditions (`cold_start`, `harness_transfer`, `problem_only`, `full_sim`) including verifying `problem_only` strips edits/outcomes/provenance and `full_sim` renders all 8 Appendix D.2 instructions without truncation.
- `ExecutionGatingInterlock` Cases 0/A/B/C/D, deadlock cap (`max_rejections`), feasibility-vs-optimality notice, step-budget reminder, head-and-tail truncation, and live `LoopbackDecodingProxy` response-hook follow-up against a local mock OpenAI server.
- Authority boundary rejection of forbidden flags, out-of-range decoding/interlock bounds, and invalid regexes.
- Pre-evaluation change manifest freeze vs post-evaluation `fixed`/`missed`/`regressed` accounting, split-overlap refusal, and zero held-out leakage into proposer/selector prompts.
- Full 4-condition CRSI comparison, generation chain, `S1`/`S2` shared-harness synthesis, source-retention tracking, Arm C `CandidateRegistry` export & fail-closed promotion gate.
- Paired statistical analysis (`paired_t_test`, exact `wilcoxon_signed_rank`, `cohens_dz`) verified against Table 3 of arXiv:2611.18856v2 (`mean +2.36`, `t(9) = 4.06`, `p = 0.003`, signed-rank `p = 0.006`, `dz = 1.28`).

Mutants that must be caught by tests:
1. Dropping source attempts when merging duplicate root causes.
2. Leaking `what`/`fixed`/`domain` fields into `problem_only` memory view.
3. Allowing `max_rejections > 3` or omitting the deadlock cap in `ExecutionGatingInterlock`.
4. Passing a held-out task ID into `X_evo` or proposer feedback.
5. Mutating SIM when no candidate is selected ($e_t = \emptyset$).

## Rollout

1. **Core implementation:** `lab/interventions/sim/{memory,harness,optimizer,stats,run_crsi_study}.py` + backwards-compatible `response_hook` in `lab/evaluation/decoding_proxy.py` + `lab/tests/test_sim_crsi.py`.
2. **Live verification:** Run a live Malyutka + `bwrap` + local Ollama CRSI pilot study (`MALA-01` → `MALA-02` / cross-model) and record honest results in `lab/evidence/M12-SIM-CRSI-STUDY.md`.
3. **Operator review:** Register resulting Arm C candidates in `CandidateRegistry`; promotion remains strictly operator-authorized.
