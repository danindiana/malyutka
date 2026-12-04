"""Continual Recursive Self-Improvement (CRSI) Proposer-Evaluator-Selector Engine.

Implements Sections 3.1–3.3, Section 4.3 (cross-family, generation chain,
shared-harness S1/S2), and Appendix D.1–D.3 of arXiv:2611.18856v2 inside
Malyutka's external adaptive laboratory (SPEC-014).

Key invariants enforced:
- S2: Strict disjointness between evolve (X_evo) and held-out (X_eval) sets;
  held-out feedback NEVER reaches Proposer, Selector, D_t, or SIM M_t.
- S3: Pre-evaluation ChangeManifest freezes predicted task fixes BEFORE
  candidate rollouts run; post-eval computes fixed/missed/regressed honestly.
- S4: U(M_t, empty) = M_t when no candidate is accepted; deterministic merge
  of identical root causes preserving full attempt history.
- S6: Immutable Arm C CandidateManifest export to CandidateRegistry with
  rollback target set to seed harness H_0 and fail-closed promotion gate.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
import json
from pathlib import Path
import re
from typing import Any, Callable
import urllib.error
import urllib.request

from evaluation.decoding_proxy import _assert_loopback
from evaluation.holdout import assert_split_disjointness
from interventions.sim.harness import (
    HarnessConfig,
    apply_harness_patch,
    diff_harnesses,
    validate_harness,
)
from interventions.sim.memory import (
    MEMORY_CONDITIONS,
    SIMAttempt,
    SelfImprovementMemory,
)
from registry.store import (
    CandidateManifest,
    CandidateRegistry,
    evaluate_promotion_gate,
    make_candidate_manifest,
)


@dataclass
class SettingInfo:
    """Provenance metadata sigma = (M, X) recorded in SIM attempts."""

    domain: str
    benchmark: str
    policy: str
    run_id: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class TaskOutcome:
    """Aggregated outcome for one task across its rollouts (0–100 scale)."""

    task_id: str
    passed: bool
    score: float
    rollouts_passed: int
    rollouts_total: int
    status: str = "task_failure"
    failure_summary: str = ""
    wall_seconds: float = 0.0
    total_tokens: int = 0

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class EvalFeedback:
    """Evaluator feedback F_t over a single split (evolve OR held_out)."""

    split: str
    score: float
    passed: int
    total: int
    per_task: dict[str, TaskOutcome]
    wall_seconds: float = 0.0
    total_tokens: int = 0

    def failing_tasks(self) -> list[str]:
        return sorted(tid for tid, o in self.per_task.items() if not o.passed)

    def passing_tasks(self) -> list[str]:
        return sorted(tid for tid, o in self.per_task.items() if o.passed)

    def to_summary_dict(self) -> dict[str, Any]:
        return {
            "split": self.split,
            "score": round(float(self.score), 2),
            "passed": int(self.passed),
            "total": int(self.total),
            "wall_seconds": round(float(self.wall_seconds), 3),
            "total_tokens": int(self.total_tokens),
            "per_task": {
                tid: {
                    "passed": o.passed,
                    "score": round(float(o.score), 2),
                    "rollouts": f"{o.rollouts_passed}/{o.rollouts_total}",
                    "status": o.status,
                    "failure_summary": o.failure_summary[:240],
                }
                for tid, o in sorted(self.per_task.items())
            },
        }


def assert_evolve_only(feedback: EvalFeedback) -> None:
    """Fail closed if held-out feedback ever attempts to enter the optimization loop (S2)."""
    if feedback.split != "evolve":
        raise ValueError(
            f"data leakage violation (SPEC-014 S2): only 'evolve' feedback may reach "
            f"proposer/selector/SIM, got split={feedback.split!r}"
        )


@dataclass
class ChangeManifest:
    """Pre-evaluation change manifest recorded before candidate rollouts (Appendix D.1)."""

    round: int
    sample: str
    problem_id: str | None
    root_cause: str
    what: str
    rationale: str
    predicted: list[str]
    patch: dict[str, Any]

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class CandidateProposal:
    manifest: ChangeManifest
    harness: HarnessConfig | None
    diff: dict[str, Any]
    screened_in: bool = False
    screen_reason: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "manifest": self.manifest.to_dict(),
            "harness_sha256": self.harness.sha256() if self.harness is not None else None,
            "diff": self.diff,
            "screened_in": self.screened_in,
            "screen_reason": self.screen_reason,
        }


@dataclass
class CandidateEvaluation:
    proposal: CandidateProposal
    feedback: EvalFeedback
    fixed: list[str]
    missed: list[str]
    regressed: list[str]
    score_delta: float

    def to_dict(self) -> dict[str, Any]:
        return {
            "sample": self.proposal.manifest.sample,
            "problem_id": self.proposal.manifest.problem_id,
            "root_cause": self.proposal.manifest.root_cause,
            "what": self.proposal.manifest.what,
            "files": self.proposal.diff.get("files_summary", ""),
            "predicted": list(self.proposal.manifest.predicted),
            "fixed": list(self.fixed),
            "missed": list(self.missed),
            "regressed": list(self.regressed),
            "passed": self.feedback.passed,
            "total": self.feedback.total,
            "score": round(self.feedback.score, 2),
            "score_delta": round(self.score_delta, 2),
        }


@dataclass
class RunHistory:
    """Ordinary target/source run history D_t (earlier evolve feedback and code diffs)."""

    rounds: list[dict[str, Any]] = field(default_factory=list)

    def append_round(
        self,
        round_num: int,
        base_score: float,
        selected: CandidateEvaluation | None,
        screened_count: int,
        proposed_count: int,
    ) -> None:
        entry: dict[str, Any] = {
            "round": round_num,
            "base_evolve_score": round(base_score, 2),
            "proposed_candidates": proposed_count,
            "screened_candidates": screened_count,
            "accepted": selected is not None,
        }
        if selected is not None:
            entry["selected_sample"] = selected.proposal.manifest.sample
            entry["selected_what"] = selected.proposal.manifest.what
            entry["files"] = selected.proposal.diff.get("files_summary", "")
            entry["unified_diff"] = selected.proposal.diff.get("unified_diff", "")[:1200]
            entry["new_evolve_score"] = round(selected.feedback.score, 2)
            entry["score_delta"] = round(selected.score_delta, 2)
            entry["fixed"] = list(selected.fixed)
            entry["missed"] = list(selected.missed)
            entry["regressed"] = list(selected.regressed)
        self.rounds.append(entry)

    def render_recent(self, max_rounds: int = 6) -> str:
        if not self.rounds:
            return "(no prior rounds in this run)"
        return json.dumps(self.rounds[-max_rounds:], indent=2)


def _extract_json_object(raw_text: str) -> dict[str, Any] | None:
    """Best-effort strict JSON object extraction from LLM output (with fenced/brace recovery)."""
    text = raw_text.strip()
    if not text:
        return None
    # Strip markdown code fences if present
    fenced = re.search(r"```(?:json)?\s*(\{.*\})\s*```", text, re.S)
    if fenced:
        text = fenced.group(1).strip()
    else:
        start = text.find("{")
        end = text.rfind("}")
        if start != -1 and end > start:
            text = text[start : end + 1]
    try:
        obj = json.loads(text)
        return obj if isinstance(obj, dict) else None
    except json.JSONDecodeError:
        # Remove trailing commas before } or ] and retry once
        cleaned = re.sub(r",\s*([}\]])", r"\1", text)
        try:
            obj = json.loads(cleaned)
            return obj if isinstance(obj, dict) else None
        except json.JSONDecodeError:
            return None


def _call_loopback_chat(
    base_url: str,
    model: str,
    system_prompt: str,
    user_prompt: str,
    temperature: float = 0.2,
    max_tokens: int = 2048,
    timeout_sec: float = 180.0,
    reasoning_effort: str | None = "none",
) -> str:
    """Call local loopback OpenAI-compatible /v1/chat/completions endpoint (fail-closed)."""
    _assert_loopback(base_url)
    url = f"{base_url.rstrip('/')}/v1/chat/completions"
    payload: dict[str, Any] = {
        "model": model,
        "temperature": temperature,
        "max_tokens": max_tokens,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
    }
    if reasoning_effort is not None:
        payload["reasoning_effort"] = reasoning_effort
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout_sec) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    choices = data.get("choices") or []
    if not choices:
        return ""
    msg = choices[0].get("message") or {}
    return str(msg.get("content") or "")


class BaseProposer:
    """Abstract proposer P(H_t, F_t, D_t; M_t) -> list[ChangeManifest]."""

    def propose(
        self,
        harness: HarnessConfig,
        feedback: EvalFeedback,
        history: RunHistory,
        memory: SelfImprovementMemory,
        condition: str,
        setting: SettingInfo,
        round_num: int,
        k_candidates: int,
    ) -> list[ChangeManifest]:
        raise NotImplementedError


class RuleBasedProposer(BaseProposer):
    """Deterministic SIM-aware proposer for reproducible tests, offline ablations, and fallback.

    Inspects failing evolve tasks and failure summaries in F_t. When SIM is available
    (full_sim), it checks prior problem entries, avoids repeating directions that already
    missed the same tasks without new evidence (Appendix D.2 rule 6), and refines
    inherited mechanisms rather than reverting them (Appendix D.2 rules 3–5).
    """

    def propose(
        self,
        harness: HarnessConfig,
        feedback: EvalFeedback,
        history: RunHistory,
        memory: SelfImprovementMemory,
        condition: str,
        setting: SettingInfo,
        round_num: int,
        k_candidates: int,
    ) -> list[ChangeManifest]:
        assert_evolve_only(feedback)
        failing = feedback.failing_tasks()
        if not failing:
            return []

        summaries = " ".join(feedback.per_task[t].failure_summary.lower() for t in failing)
        sim_view = memory.project_view(condition)
        prior_problems = (sim_view or {}).get("problems") or []

        def _find_problem_id(keyword: str) -> str | None:
            for p in prior_problems:
                if keyword in str(p.get("name", "")).lower():
                    return str(p["id"])
            return None

        def _already_tried_what(keyword: str) -> bool:
            if condition != "full_sim":
                return False
            for p in prior_problems:
                for att in (p.get("attempts") or []):
                    if keyword in str(att.get("what", "")).lower() and not att.get("fixed"):
                        return True
            return False

        candidates: list[ChangeManifest] = []

        # 1. Premature completion / execution-gating interlock
        if (
            not harness.interlock.get("enabled")
            or ("unverified" in summaries and not harness.interlock.get("block_on_unverified_write"))
            or ("error" in summaries and not harness.interlock.get("block_on_terminal_error"))
        ):
            pid = _find_problem_id("premature completion")
            patch_il = {
                "enabled": True,
                "max_rejections": 2,
                "block_on_terminal_error": True,
                "block_on_empty_reply": True,
                "block_on_unverified_write": True,
            }
            if "zero_exec" in summaries or "no command" in summaries:
                patch_il["block_on_zero_execution"] = True
            candidates.append(
                ChangeManifest(
                    round=round_num,
                    sample="",
                    problem_id=pid,
                    root_cause="premature completion without execution verification",
                    what="Enable ExecutionGatingInterlock to block completion after terminal errors, empty replies, or unverified file writes",
                    rationale="Failing evolve traces show agent stopping before verifying edits with shell execution.",
                    predicted=failing[: min(3, len(failing))],
                    patch={"interlock": patch_il},
                )
            )

        # 2. Decoding calibration (temperature / presence_penalty)
        if float(harness.decoding.get("temperature", 0.6)) > 0.25 and not _already_tried_what("temperature 0.2"):
            pid = _find_problem_id("decoding")
            candidates.append(
                ChangeManifest(
                    round=round_num,
                    sample="",
                    problem_id=pid,
                    root_cause="high-variance decoding causing tool-loop instability",
                    what="Calibrate decoding to temperature 0.2 with bounded presence_penalty 0.5",
                    rationale="Lower sampling temperature stabilizes multi-file edits while bounded presence_penalty prevents infinite loops.",
                    predicted=failing[: min(4, len(failing))],
                    patch={"decoding": {"temperature": 0.2, "presence_penalty": 0.5}},
                )
            )

        # 3. Feasibility vs optimality / edge-case verification checklist (Appendix F.2.2)
        if (
            ("suboptimal" in summaries or "edge" in summaries or "feasib" in summaries or "partial" in summaries)
            and "edge_case_audit" not in harness.prompt_sections
        ):
            pid = _find_problem_id("suboptimal") or _find_problem_id("edge")
            candidates.append(
                ChangeManifest(
                    round=round_num,
                    sample="",
                    problem_id=pid,
                    root_cause="premature termination on feasible or example-only solutions",
                    what="Add edge-case and contract verification checklist with feasibility notice in ExecutionGatingInterlock",
                    rationale="Passing a single example only proves feasibility; edge cases, empty inputs, and exact return types must be audited.",
                    predicted=failing[: min(3, len(failing))],
                    patch={
                        "prompt_sections": {
                            "edge_case_audit": (
                                "Passing one example does not prove correctness. Test empty inputs, "
                                "boundary values, negative/invalid inputs, and exact return types before completing."
                            )
                        },
                        "interlock": {
                            "feasibility_notice_patterns": [
                                r"(?:ALL CHECKS PASSED|ASSERTIONS PASSED).*?(?:score|cost|passed)\s*[:=]\s*\d+",
                            ],
                            "completion_checklist": [
                                "Verify all workspace files were re-run via python3 after the final edit.",
                                "Test boundary, empty, and malformed inputs against the task specification.",
                            ],
                        },
                    },
                )
            )

        # 4. Loop guard & step-budget reminder (Appendix F.5.1, F.5.3)
        if not harness.loop_guard.get("enabled"):
            pid = _find_problem_id("loop") or _find_problem_id("halt")
            candidates.append(
                ChangeManifest(
                    round=round_num,
                    sample="",
                    problem_id=pid,
                    root_cause="repeated tool calls and step-budget exhaustion without finalizing",
                    what="Enable loop_guard with repeated-action detection, sandbox env hints, and 75% step-budget reminder",
                    rationale="Prevents models from looping after writing a working patch or wasting steps on sandbox path/python errors.",
                    predicted=failing[: min(3, len(failing))],
                    patch={
                        "loop_guard": {
                            "enabled": True,
                            "repeat_window": 4,
                            "repeat_threshold": 2,
                            "step_budget_ratio": 0.75,
                            "env_error_hints": True,
                        }
                    },
                )
            )

        # 5. Deliverable contract & schema hygiene (Appendix F.4 P3)
        if "contract_hygiene" not in harness.prompt_sections:
            pid = _find_problem_id("contract") or _find_problem_id("schema")
            candidates.append(
                ChangeManifest(
                    round=round_num,
                    sample="",
                    problem_id=pid,
                    root_cause="deliverable violates external verifier API contract or schema",
                    what="Add deliverable API signature, return-type, and multi-file import verification guidelines",
                    rationale="Internally plausible edits fail hidden oracle cases when function signatures, return types, or helper imports drift.",
                    predicted=failing[: min(3, len(failing))],
                    patch={
                        "prompt_sections": {
                            "contract_hygiene": (
                                "Preserve the exact public API signature, parameter defaults, and return types. "
                                "Inspect every helper module in the workspace before editing and run a python3 script "
                                "testing both nominal and adversarial cases."
                            )
                        }
                    },
                )
            )

        # 6. Head-and-tail tool output truncation (Appendix F.5.3)
        if not harness.tool_output_truncation.get("enabled"):
            pid = _find_problem_id("truncat") or _find_problem_id("context")
            candidates.append(
                ChangeManifest(
                    round=round_num,
                    sample="",
                    problem_id=pid,
                    root_cause="overlong tool outputs obscuring tracebacks and context",
                    what="Enable head-and-tail tool output truncation (max 6000 chars, 2500 head / 2500 tail)",
                    rationale="Preserves both command headers and final error tracebacks within bounded context.",
                    predicted=failing[: min(2, len(failing))],
                    patch={
                        "tool_output_truncation": {
                            "enabled": True,
                            "max_chars": 6000,
                            "head_chars": 2500,
                            "tail_chars": 2500,
                        }
                    },
                )
            )

        # Assign sequential sample IDs s1..sk
        out = candidates[: max(1, k_candidates)]
        for idx, m in enumerate(out, start=1):
            m.sample = f"s{idx}"
        return out


class OllamaLLMProposer(BaseProposer):
    """Local loopback LLM Proposer P(H_t, F_t, D_t; M_t) with full SIM injection."""

    def __init__(
        self,
        base_url: str,
        model: str,
        temperature: float = 0.3,
        max_tokens: int = 2048,
        timeout_sec: float = 180.0,
        fallback_proposer: BaseProposer | None = None,
    ) -> None:
        _assert_loopback(base_url)
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.temperature = temperature
        self.max_tokens = max_tokens
        self.timeout_sec = timeout_sec
        self.fallback_proposer = fallback_proposer

    def build_prompts(
        self,
        harness: HarnessConfig,
        feedback: EvalFeedback,
        history: RunHistory,
        memory: SelfImprovementMemory,
        condition: str,
        setting: SettingInfo,
        round_num: int,
        k_candidates: int,
    ) -> tuple[str, str]:
        assert_evolve_only(feedback)
        sim_block = memory.render_for_prompt(
            condition=condition,
            current_domain=setting.domain,
            current_benchmark=setting.benchmark,
            current_policy=setting.policy,
        )
        system_prompt = (
            "You are a harness optimization engineer performing Continual Recursive Self-Improvement (CRSI) "
            "for Malyutka's external advisory harness layer. Policy model weights are frozen and Malyutka's "
            "Nim security/sandbox kernel cannot be modified.\n\n"
            "You may only propose declarative patches over these five harness sections:\n"
            "1. decoding: {temperature (0..1.5), top_p (0.1..1.0), presence_penalty (0..2.0), max_tokens (256..8192), max_steps (4..24), reasoning_effort ('none'|'low'|'medium'|'high'|null)}\n"
            "2. prompt_sections: {section_name: concise_text_or_null_to_remove}\n"
            "3. tool_output_truncation: {enabled, max_chars (500..64000), head_chars (>=200), tail_chars (>=200)}\n"
            "4. loop_guard: {enabled, repeat_window (2..12), repeat_threshold (2..window), step_budget_ratio (0.25..0.98), env_error_hints}\n"
            "5. interlock: {enabled, max_rejections (0..3), block_on_terminal_error, block_on_empty_reply, block_on_zero_execution, min_executed_commands (0..3), block_on_unverified_write, error_patterns, feasibility_notice_patterns, feasibility_notice_text, completion_checklist}\n\n"
            "Return ONLY a valid JSON object of the form:\n"
            '{"candidates": [{"problem_id": "P1" or null, "root_cause": "concise diagnosis", '
            '"what": "concise description of edit", "rationale": "why this fixes the diagnosis", '
            '"predicted": ["task_id_1"], "patch": {...}}]}\n'
            f"Generate up to {k_candidates} diverse, non-empty, valid candidate patches."
        )
        if sim_block:
            system_prompt = system_prompt + "\n\n" + sim_block

        user_prompt = (
            f"Round: {round_num}\n"
            f"Setting: {json.dumps(setting.to_dict())}\n\n"
            f"Current Harness H_t:\n{json.dumps(harness.canonical_body(), indent=2)}\n\n"
            f"Evolve-Set Feedback F_t (ONLY evolve tasks):\n{json.dumps(feedback.to_summary_dict(), indent=2)}\n\n"
            f"Recent Run History D_t:\n{history.render_recent()}\n\n"
            f"Propose up to {k_candidates} candidate harness patches targeting the failing evolve tasks. "
            "Respond with strict JSON only."
        )
        return system_prompt, user_prompt

    def propose(
        self,
        harness: HarnessConfig,
        feedback: EvalFeedback,
        history: RunHistory,
        memory: SelfImprovementMemory,
        condition: str,
        setting: SettingInfo,
        round_num: int,
        k_candidates: int,
    ) -> list[ChangeManifest]:
        sys_p, usr_p = self.build_prompts(
            harness, feedback, history, memory, condition, setting, round_num, k_candidates
        )
        parsed: dict[str, Any] | None = None
        try:
            raw = _call_loopback_chat(
                base_url=self.base_url,
                model=self.model,
                system_prompt=sys_p,
                user_prompt=usr_p,
                temperature=self.temperature,
                max_tokens=self.max_tokens,
                timeout_sec=self.timeout_sec,
            )
            parsed = _extract_json_object(raw)
        except Exception:
            parsed = None

        manifests: list[ChangeManifest] = []
        raw_cands = (parsed or {}).get("candidates")
        if isinstance(raw_cands, list):
            for idx, item in enumerate(raw_cands[:k_candidates], start=1):
                if not isinstance(item, dict) or not isinstance(item.get("patch"), dict):
                    continue
                pid = item.get("problem_id")
                pid_str = str(pid).strip() if isinstance(pid, str) and pid.strip() else None
                rc = str(item.get("root_cause") or "").strip()
                what = str(item.get("what") or "").strip()
                if not rc and pid_str:
                    existing = memory.get_problem(pid_str)
                    rc = existing.name if existing else f"harness issue ({pid_str})"
                if not rc or not what:
                    continue
                preds = item.get("predicted")
                pred_list = [str(x) for x in preds] if isinstance(preds, list) else []
                manifests.append(
                    ChangeManifest(
                        round=round_num,
                        sample=f"s{idx}",
                        problem_id=pid_str,
                        root_cause=rc,
                        what=what,
                        rationale=str(item.get("rationale") or what),
                        predicted=pred_list,
                        patch=item["patch"],
                    )
                )

        if not manifests and self.fallback_proposer is not None:
            return self.fallback_proposer.propose(
                harness, feedback, history, memory, condition, setting, round_num, k_candidates
            )
        return manifests


class TwoStageSelector:
    """Two-stage Selector S(H_t, F_t, C_t, F_t^C; M_t) -> H_{t+1} (Section 3.1).

    Stage 1 (screen): validates safety/authority invariants, non-empty diff, and
    deduplicates identical candidates BEFORE execution (screened-out candidates
    spend zero rollouts).

    Stage 2 (select): evaluates post-execution evolve results F_t^C against F_t,
    computing fixed/missed/regressed task lists and choosing either the best
    improving candidate or None (keeping H_{t+1} = H_t and e_t = empty).
    """

    def __init__(
        self,
        min_score_gain: float = 0.0,
        allow_zero_gain_if_fixes_predicted: bool = False,
        llm_base_url: str | None = None,
        llm_model: str | None = None,
        timeout_sec: float = 120.0,
    ) -> None:
        self.min_score_gain = float(min_score_gain)
        self.allow_zero_gain_if_fixes_predicted = bool(allow_zero_gain_if_fixes_predicted)
        if llm_base_url is not None:
            _assert_loopback(llm_base_url)
        self.llm_base_url = llm_base_url.rstrip("/") if llm_base_url else None
        self.llm_model = llm_model
        self.timeout_sec = float(timeout_sec)

    def screen(
        self,
        base_harness: HarnessConfig,
        manifests: list[ChangeManifest],
        evolve_task_ids: set[str],
    ) -> list[CandidateProposal]:
        seen_hashes: set[str] = {base_harness.sha256()}
        proposals: list[CandidateProposal] = []
        for m in manifests:
            # Clamp predictions strictly to known evolve task IDs (S2)
            m.predicted = [tid for tid in m.predicted if tid in evolve_task_ids]
            try:
                cand_id = f"{base_harness.seed_name}-r{m.round}-{m.sample}"
                cand_harness, _ = apply_harness_patch(base_harness, m.patch, new_harness_id=cand_id)
                validate_harness(cand_harness)
                diff = diff_harnesses(base_harness, cand_harness)
                if not diff["changed"]:
                    proposals.append(
                        CandidateProposal(
                            manifest=m,
                            harness=cand_harness,
                            diff=diff,
                            screened_in=False,
                            screen_reason="no_behavioral_diff",
                        )
                    )
                    continue
                h_hash = cand_harness.sha256()
                if h_hash in seen_hashes:
                    proposals.append(
                        CandidateProposal(
                            manifest=m,
                            harness=cand_harness,
                            diff=diff,
                            screened_in=False,
                            screen_reason="duplicate_candidate_hash",
                        )
                    )
                    continue
                seen_hashes.add(h_hash)
                proposals.append(
                    CandidateProposal(
                        manifest=m,
                        harness=cand_harness,
                        diff=diff,
                        screened_in=True,
                        screen_reason="passed_screening",
                    )
                )
            except Exception as exc:
                proposals.append(
                    CandidateProposal(
                        manifest=m,
                        harness=None,
                        diff={"changed": False, "modified_components": [], "files_summary": "invalid"},
                        screened_in=False,
                        screen_reason=f"invalid_patch:{exc}",
                    )
                )
        return proposals

    def evaluate_outcomes(
        self,
        base_feedback: EvalFeedback,
        proposal: CandidateProposal,
        cand_feedback: EvalFeedback,
    ) -> CandidateEvaluation:
        assert_evolve_only(base_feedback)
        assert_evolve_only(cand_feedback)
        fixed: list[str] = []
        missed: list[str] = []
        regressed: list[str] = []

        for tid in proposal.manifest.predicted:
            b = base_feedback.per_task.get(tid)
            c = cand_feedback.per_task.get(tid)
            if c is not None and c.passed and (b is None or not b.passed or c.score > b.score):
                fixed.append(tid)
            else:
                missed.append(tid)

        for tid, b in sorted(base_feedback.per_task.items()):
            c = cand_feedback.per_task.get(tid)
            if b.passed and (c is None or not c.passed):
                regressed.append(tid)

        return CandidateEvaluation(
            proposal=proposal,
            feedback=cand_feedback,
            fixed=fixed,
            missed=missed,
            regressed=regressed,
            score_delta=cand_feedback.score - base_feedback.score,
        )

    def select(
        self,
        base_harness: HarnessConfig,
        base_feedback: EvalFeedback,
        evaluations: list[CandidateEvaluation],
        memory: SelfImprovementMemory,
        condition: str,
        setting: SettingInfo,
    ) -> CandidateEvaluation | None:
        assert_evolve_only(base_feedback)
        if not evaluations:
            return None

        # Optional LLM selector conditioned on complete SIM (Eq. 3, Appendix D.2)
        if self.llm_base_url and self.llm_model:
            chosen = self._select_via_llm(base_harness, base_feedback, evaluations, memory, condition, setting)
            if chosen is not None:
                return chosen

        # Deterministic selection weighing performance, regressions, prediction hits, and complexity
        eligible: list[CandidateEvaluation] = []
        for ev in evaluations:
            if ev.score_delta > self.min_score_gain + 1e-9:
                eligible.append(ev)
            elif (
                self.allow_zero_gain_if_fixes_predicted
                and abs(ev.score_delta) <= 1e-9
                and len(ev.fixed) > 0
                and len(ev.regressed) == 0
            ):
                eligible.append(ev)

        if not eligible:
            return None

        eligible.sort(
            key=lambda ev: (
                ev.score_delta,
                -len(ev.regressed),
                len(ev.fixed),
                -len(ev.proposal.diff.get("modified_components") or []),
            ),
            reverse=True,
        )
        return eligible[0]

    def _select_via_llm(
        self,
        base_harness: HarnessConfig,
        base_feedback: EvalFeedback,
        evaluations: list[CandidateEvaluation],
        memory: SelfImprovementMemory,
        condition: str,
        setting: SettingInfo,
    ) -> CandidateEvaluation | None:
        sim_block = memory.render_for_prompt(
            condition=condition,
            current_domain=setting.domain,
            current_benchmark=setting.benchmark,
            current_policy=setting.policy,
        )
        system_prompt = (
            "You are the Selector in a Continual Recursive Self-Improvement (CRSI) loop. "
            "Weigh evolve-set score improvement, regressions, complexity, domain specificity, "
            "and Self-Improvement Memory history. Return ONLY JSON: "
            '{"selected_sample": "s1" or "NONE", "reason": "..."}'
        )
        if sim_block:
            system_prompt = system_prompt + "\n\n" + sim_block
        user_prompt = (
            f"Setting: {json.dumps(setting.to_dict())}\n"
            f"Base evolve score: {base_feedback.score:.2f} ({base_feedback.passed}/{base_feedback.total})\n"
            f"Evaluated candidates:\n{json.dumps([e.to_dict() for e in evaluations], indent=2)}\n"
            "Choose the single best candidate sample if it genuinely improves the harness without "
            "unjustified regressions or overfitting, or return NONE."
        )
        try:
            raw = _call_loopback_chat(
                base_url=self.llm_base_url or "",
                model=self.llm_model or "",
                system_prompt=system_prompt,
                user_prompt=user_prompt,
                temperature=0.0,
                max_tokens=512,
                timeout_sec=self.timeout_sec,
            )
            parsed = _extract_json_object(raw)
        except Exception:
            return None
        if not parsed:
            return None
        sample = str(parsed.get("selected_sample") or "").strip()
        if not sample or sample.upper() == "NONE":
            return None
        for ev in evaluations:
            if ev.proposal.manifest.sample == sample and ev.score_delta >= self.min_score_gain - 1e-9:
                return ev
        return None


@dataclass
class RSIRunResult:
    condition: str
    setting: SettingInfo
    seed_harness: HarnessConfig
    starting_harness: HarnessConfig
    final_harness: HarnessConfig
    final_memory: SelfImprovementMemory
    before_evolve: EvalFeedback
    after_evolve: EvalFeedback
    before_eval: EvalFeedback
    after_eval: EvalFeedback
    rounds: list[dict[str, Any]]
    source_retention_trace: list[dict[str, Any]] = field(default_factory=list)

    @property
    def target_gain(self) -> float:
        return self.after_eval.score - self.before_eval.score

    def to_summary_dict(self) -> dict[str, Any]:
        return {
            "condition": self.condition,
            "setting": self.setting.to_dict(),
            "starting_harness_sha256": self.starting_harness.sha256(),
            "final_harness_sha256": self.final_harness.sha256(),
            "sim_sha256": self.final_memory.sha256(),
            "sim_problem_count": len(self.final_memory.problems),
            "sim_attempt_count": self.final_memory.total_attempts(),
            "before_evolve_score": round(self.before_evolve.score, 2),
            "after_evolve_score": round(self.after_evolve.score, 2),
            "before_eval_score": round(self.before_eval.score, 2),
            "after_eval_score": round(self.after_eval.score, 2),
            "target_gain": round(self.target_gain, 2),
            "rounds_completed": len(self.rounds),
            "accepted_rounds": sum(1 for r in self.rounds if r.get("accepted")),
            "source_retention_trace": self.source_retention_trace,
        }


# Evaluator signature: (harness, task_ids, split_name, round_tag) -> EvalFeedback
EvaluatorFn = Callable[[HarnessConfig, list[str], str, str], EvalFeedback]


class CRSIEngine:
    """Orchestrates source RSI, cross-dataset/cross-model CRSI, chains, and synthesis."""

    def run_rsi(
        self,
        seed_harness: HarnessConfig,
        starting_harness: HarnessConfig,
        evolve_task_ids: list[str],
        held_out_task_ids: list[str],
        evaluator_fn: EvaluatorFn,
        proposer: BaseProposer,
        selector: TwoStageSelector,
        setting: SettingInfo,
        rounds: int = 10,
        k_candidates: int = 5,
        condition: str = "full_sim",
        initial_memory: SelfImprovementMemory | None = None,
        out_dir: Path | None = None,
        workspace_dir: Path | None = None,
        eval_per_round_diagnostic: bool = False,
        source_retention_task_ids: list[str] | None = None,
        source_retention_evaluator: EvaluatorFn | None = None,
    ) -> RSIRunResult:
        """Execute one complete N-round RSI / CRSI optimization run."""
        if condition not in MEMORY_CONDITIONS:
            raise ValueError(f"unknown condition: {condition!r}")
        if rounds < 1 or k_candidates < 1:
            raise ValueError("rounds and k_candidates must be >= 1")
        if not evolve_task_ids or not held_out_task_ids:
            raise ValueError("both evolve_task_ids and held_out_task_ids must be non-empty")

        # Invariant S2: Fail closed if evolve and held-out sets overlap
        assert_split_disjointness(set(evolve_task_ids), set(), set(held_out_task_ids))
        validate_harness(seed_harness)
        validate_harness(starting_harness)

        if condition in ("cold_start", "harness_transfer"):
            memory = SelfImprovementMemory.create_empty()
        else:
            memory = initial_memory.clone() if initial_memory is not None else SelfImprovementMemory.create_empty()

        if out_dir is not None:
            out_dir.mkdir(parents=True, exist_ok=True)
            memory.save(out_dir / "sim_initial.json", workspace_dir=workspace_dir)

        current_harness = starting_harness.clone()
        before_eval = evaluator_fn(current_harness, list(held_out_task_ids), "held_out", "r0-before-eval")
        before_evolve = evaluator_fn(current_harness, list(evolve_task_ids), "evolve", "r0-before-evolve")
        assert_evolve_only(before_evolve)
        current_evolve = before_evolve

        history = RunHistory()
        round_records: list[dict[str, Any]] = []
        source_retention_trace: list[dict[str, Any]] = []

        if source_retention_task_ids and source_retention_evaluator is not None:
            ret0 = source_retention_evaluator(current_harness, list(source_retention_task_ids), "held_out", "r0-source-ret")
            source_retention_trace.append({"round": 0, "score": round(ret0.score, 2), "passed": ret0.passed, "total": ret0.total})

        evolve_id_set = set(evolve_task_ids)

        for r in range(1, rounds + 1):
            manifests = proposer.propose(
                harness=current_harness,
                feedback=current_evolve,
                history=history,
                memory=memory,
                condition=condition,
                setting=setting,
                round_num=r,
                k_candidates=k_candidates,
            )

            # Freeze pre-evaluation change manifest BEFORE candidate execution (Appendix D.1, S3)
            if out_dir is not None:
                (out_dir / f"round_{r:02d}_change_manifest.json").write_text(
                    json.dumps([m.to_dict() for m in manifests], indent=2) + "\n",
                    encoding="utf-8",
                )

            proposals = selector.screen(current_harness, manifests, evolve_id_set)
            screened_in = [p for p in proposals if p.screened_in and p.harness is not None]

            evaluations: list[CandidateEvaluation] = []
            for prop in screened_in:
                assert prop.harness is not None
                cand_fb = evaluator_fn(
                    prop.harness,
                    list(evolve_task_ids),
                    "evolve",
                    f"r{r}-{prop.manifest.sample}-evolve",
                )
                assert_evolve_only(cand_fb)
                evaluations.append(selector.evaluate_outcomes(current_evolve, prop, cand_fb))

            chosen = selector.select(
                base_harness=current_harness,
                base_feedback=current_evolve,
                evaluations=evaluations,
                memory=memory,
                condition=condition,
                setting=setting,
            )

            base_score_before = current_evolve.score
            if chosen is not None and chosen.proposal.harness is not None:
                current_harness = chosen.proposal.harness.clone()
                current_evolve = chosen.feedback
                if condition in ("problem_only", "full_sim"):
                    attempt = SIMAttempt(
                        round=r,
                        sample=chosen.proposal.manifest.sample,
                        accepted=True,
                        backfilled=False,
                        what=chosen.proposal.manifest.what,
                        rationale=chosen.proposal.manifest.rationale,
                        files=str(chosen.proposal.diff.get("files_summary", "")),
                        predicted=list(chosen.proposal.manifest.predicted),
                        fixed=list(chosen.fixed),
                        missed=list(chosen.missed),
                        regressed=list(chosen.regressed),
                        passed=chosen.feedback.passed,
                        total=chosen.feedback.total,
                        score=chosen.feedback.score,
                        domain=setting.domain,
                        benchmark=setting.benchmark,
                        policy=setting.policy,
                    )
                    memory = memory.update(
                        {
                            "problem_id": chosen.proposal.manifest.problem_id,
                            "root_cause": chosen.proposal.manifest.root_cause,
                            "attempt": attempt,
                        }
                    )
            else:
                # Explicitly preserve U(M_t, empty) = M_t (Section 3.2, S4)
                memory = memory.update(None)

            history.append_round(
                round_num=r,
                base_score=base_score_before,
                selected=chosen,
                screened_count=len(screened_in),
                proposed_count=len(proposals),
            )

            rec: dict[str, Any] = {
                "round": r,
                "proposed": len(proposals),
                "screened_in": len(screened_in),
                "accepted": chosen is not None,
                "evolve_score": round(current_evolve.score, 2),
                "harness_sha256": current_harness.sha256(),
                "selected": chosen.to_dict() if chosen is not None else None,
            }

            # Optional offline diagnostic held-out trace (never passed back to P, S, D_t, or M_t)
            if eval_per_round_diagnostic:
                diag_eval = evaluator_fn(current_harness, list(held_out_task_ids), "held_out", f"r{r}-diag-eval")
                rec["diagnostic_held_out_score"] = round(diag_eval.score, 2)

            if source_retention_task_ids and source_retention_evaluator is not None:
                ret_r = source_retention_evaluator(
                    current_harness, list(source_retention_task_ids), "held_out", f"r{r}-source-ret"
                )
                source_retention_trace.append(
                    {"round": r, "score": round(ret_r.score, 2), "passed": ret_r.passed, "total": ret_r.total}
                )

            round_records.append(rec)

            if out_dir is not None:
                memory.save(out_dir / "sim_latest.json", workspace_dir=workspace_dir)
                (out_dir / "harness_latest.json").write_text(
                    json.dumps(current_harness.to_dict(), indent=2) + "\n",
                    encoding="utf-8",
                )

        if eval_per_round_diagnostic and round_records and "diagnostic_held_out_score" in round_records[-1]:
            after_eval = evaluator_fn(current_harness, list(held_out_task_ids), "held_out", "final-eval")
        else:
            after_eval = evaluator_fn(current_harness, list(held_out_task_ids), "held_out", "final-eval")

        result = RSIRunResult(
            condition=condition,
            setting=setting,
            seed_harness=seed_harness.clone(),
            starting_harness=starting_harness.clone(),
            final_harness=current_harness.clone(),
            final_memory=memory.clone(),
            before_evolve=before_evolve,
            after_evolve=current_evolve,
            before_eval=before_eval,
            after_eval=after_eval,
            rounds=round_records,
            source_retention_trace=source_retention_trace,
        )
        if out_dir is not None:
            (out_dir / "run_summary.json").write_text(
                json.dumps(result.to_summary_dict(), indent=2) + "\n",
                encoding="utf-8",
            )
            memory.save(out_dir / "sim_final.json", workspace_dir=workspace_dir)
            (out_dir / "harness_final.json").write_text(
                json.dumps(current_harness.to_dict(), indent=2) + "\n",
                encoding="utf-8",
            )
        return result

    def run_crsi_comparison(
        self,
        seed_harness: HarnessConfig,
        source_result: RSIRunResult,
        target_evolve_ids: list[str],
        target_held_out_ids: list[str],
        target_evaluator_fn: EvaluatorFn,
        proposer: BaseProposer,
        selector: TwoStageSelector,
        target_setting: SettingInfo,
        rounds: int = 10,
        k_candidates: int = 5,
        conditions: tuple[str, ...] = MEMORY_CONDITIONS,
        out_dir: Path | None = None,
        workspace_dir: Path | None = None,
        source_retention_task_ids: list[str] | None = None,
        source_retention_evaluator: EvaluatorFn | None = None,
    ) -> dict[str, RSIRunResult]:
        """Run matched 4-condition CRSI ablation from the exact same (H_S, M_S) (Figure 6)."""
        results: dict[str, RSIRunResult] = {}
        for cond in conditions:
            if cond == "cold_start":
                start_h = seed_harness.clone()
                init_mem = SelfImprovementMemory.create_empty()
            else:
                start_h = source_result.final_harness.clone()
                if cond == "harness_transfer":
                    init_mem = SelfImprovementMemory.create_empty()
                else:
                    init_mem = source_result.final_memory.carry_forward(
                        source_arm=source_result.setting.run_id or "source_rsi",
                        source_domain=source_result.setting.domain,
                        source_benchmark=source_result.setting.benchmark,
                        source_policy=source_result.setting.policy,
                        into_arm=f"{target_setting.run_id or 'target_crsi'}:{cond}",
                    )
            cond_dir = (out_dir / cond) if out_dir is not None else None
            results[cond] = self.run_rsi(
                seed_harness=seed_harness,
                starting_harness=start_h,
                evolve_task_ids=target_evolve_ids,
                held_out_task_ids=target_held_out_ids,
                evaluator_fn=target_evaluator_fn,
                proposer=proposer,
                selector=selector,
                setting=SettingInfo(
                    domain=target_setting.domain,
                    benchmark=target_setting.benchmark,
                    policy=target_setting.policy,
                    run_id=f"{target_setting.run_id or 'target'}:{cond}",
                ),
                rounds=rounds,
                k_candidates=k_candidates,
                condition=cond,
                initial_memory=init_mem,
                out_dir=cond_dir,
                workspace_dir=workspace_dir,
                source_retention_task_ids=source_retention_task_ids,
                source_retention_evaluator=source_retention_evaluator,
            )
        return results

    def run_generation_chain(
        self,
        seed_harness: HarnessConfig,
        generations: list[dict[str, Any]],
        evolve_task_ids: list[str],
        held_out_task_ids: list[str],
        proposer: BaseProposer,
        selector: TwoStageSelector,
        domain: str,
        benchmark: str,
        rounds: int = 5,
        k_candidates: int = 3,
    ) -> list[dict[str, Any]]:
        """Continual RSI across sequential model generations vs Fresh RSI (Section 4.3.2, Table 1).

        Each entry in ``generations`` is ``{"policy": str, "evaluator": EvaluatorFn}``.
        """
        rows: list[dict[str, Any]] = []
        carried_harness = seed_harness.clone()
        carried_memory = SelfImprovementMemory.create_empty()
        prev_policy = ""

        for idx, gen in enumerate(generations):
            policy = str(gen["policy"])
            ev_fn: EvaluatorFn = gen["evaluator"]

            fresh = self.run_rsi(
                seed_harness=seed_harness,
                starting_harness=seed_harness,
                evolve_task_ids=evolve_task_ids,
                held_out_task_ids=held_out_task_ids,
                evaluator_fn=ev_fn,
                proposer=proposer,
                selector=selector,
                setting=SettingInfo(domain=domain, benchmark=benchmark, policy=policy, run_id=f"fresh-{policy}"),
                rounds=rounds,
                k_candidates=k_candidates,
                condition="cold_start",
            )

            init_mem = (
                carried_memory.carry_forward(
                    source_arm=f"crsi-{prev_policy}",
                    source_domain=domain,
                    source_benchmark=benchmark,
                    source_policy=prev_policy,
                    into_arm=f"crsi-{policy}",
                )
                if idx > 0
                else SelfImprovementMemory.create_empty()
            )
            crsi = self.run_rsi(
                seed_harness=seed_harness,
                starting_harness=carried_harness,
                evolve_task_ids=evolve_task_ids,
                held_out_task_ids=held_out_task_ids,
                evaluator_fn=ev_fn,
                proposer=proposer,
                selector=selector,
                setting=SettingInfo(domain=domain, benchmark=benchmark, policy=policy, run_id=f"crsi-{policy}"),
                rounds=rounds,
                k_candidates=k_candidates,
                condition="full_sim",
                initial_memory=init_mem,
            )

            carried_harness = crsi.final_harness.clone()
            carried_memory = crsi.final_memory.clone()
            prev_policy = policy

            rows.append(
                {
                    "policy": policy,
                    "seed_score": round(fresh.before_eval.score, 2),
                    "fresh_rsi_score": round(fresh.after_eval.score, 2),
                    "crsi_score": round(crsi.after_eval.score, 2),
                    "crsi_minus_fresh": round(crsi.after_eval.score - fresh.after_eval.score, 2),
                }
            )
        return rows

    def run_shared_harness_synthesis(
        self,
        seed_harness: HarnessConfig,
        models: list[dict[str, Any]],
        evolve_task_ids: list[str],
        held_out_task_ids: list[str],
        proposer: BaseProposer,
        selector: TwoStageSelector,
        domain: str,
        benchmark: str,
        mode: str = "unified",
        rounds: int = 5,
        k_candidates: int = 3,
    ) -> dict[str, Any]:
        """Construct one shared harness for multiple policy models (Section 4.3.3, Table 2).

        - ``mode="sequential"`` (S1): sequential CRSI passing (H, M) from model i to i+1.
        - ``mode="unified"`` (S2): pool equal-weight evolve feedback across all models each round.
        """
        if mode not in ("sequential", "unified"):
            raise ValueError(f"mode must be 'sequential' or 'unified', got {mode!r}")
        if not models:
            raise ValueError("models must be non-empty")

        if mode == "sequential":
            h = seed_harness.clone()
            mem = SelfImprovementMemory.create_empty()
            prev_policy = ""
            for idx, m in enumerate(models):
                pol = str(m["policy"])
                if idx > 0:
                    mem = mem.carry_forward(
                        source_arm=f"seq-{prev_policy}",
                        source_domain=domain,
                        source_benchmark=benchmark,
                        source_policy=prev_policy,
                        into_arm=f"seq-{pol}",
                    )
                res = self.run_rsi(
                    seed_harness=seed_harness,
                    starting_harness=h,
                    evolve_task_ids=evolve_task_ids,
                    held_out_task_ids=held_out_task_ids,
                    evaluator_fn=m["evaluator"],
                    proposer=proposer,
                    selector=selector,
                    setting=SettingInfo(domain=domain, benchmark=benchmark, policy=pol, run_id=f"s1-{pol}"),
                    rounds=rounds,
                    k_candidates=k_candidates,
                    condition="full_sim",
                    initial_memory=mem,
                )
                h = res.final_harness.clone()
                mem = res.final_memory.clone()
                prev_policy = pol
            shared_harness = h
            shared_memory = mem
        else:
            # S2 Unified Synthesis: pool equal-weight feedback across all policy models
            def pooled_eval(harness: HarnessConfig, task_ids: list[str], split: str, tag: str) -> EvalFeedback:
                per_model_fbs = [
                    m["evaluator"](harness, task_ids, split, f"{tag}-{m['policy']}") for m in models
                ]
                mean_score = sum(fb.score for fb in per_model_fbs) / len(per_model_fbs)
                total_passed = sum(fb.passed for fb in per_model_fbs)
                total_trials = sum(fb.total for fb in per_model_fbs)
                pooled_tasks: dict[str, TaskOutcome] = {}
                for tid in task_ids:
                    outs = [fb.per_task[tid] for fb in per_model_fbs if tid in fb.per_task]
                    t_score = sum(o.score for o in outs) / len(outs)
                    t_pass = all(o.passed for o in outs)
                    fails = "; ".join(
                        f"{m['policy']}:{o.failure_summary}"
                        for m, o in zip(models, outs)
                        if not o.passed and o.failure_summary
                    )
                    pooled_tasks[tid] = TaskOutcome(
                        task_id=tid,
                        passed=t_pass,
                        score=t_score,
                        rollouts_passed=sum(o.rollouts_passed for o in outs),
                        rollouts_total=sum(o.rollouts_total for o in outs),
                        status="pass" if t_pass else "task_failure",
                        failure_summary=fails,
                    )
                return EvalFeedback(
                    split=split,
                    score=mean_score,
                    passed=total_passed,
                    total=total_trials,
                    per_task=pooled_tasks,
                    wall_seconds=sum(fb.wall_seconds for fb in per_model_fbs),
                    total_tokens=sum(fb.total_tokens for fb in per_model_fbs),
                )

            policy_names = "+".join(str(m["policy"]) for m in models)
            res = self.run_rsi(
                seed_harness=seed_harness,
                starting_harness=seed_harness,
                evolve_task_ids=evolve_task_ids,
                held_out_task_ids=held_out_task_ids,
                evaluator_fn=pooled_eval,
                proposer=proposer,
                selector=selector,
                setting=SettingInfo(domain=domain, benchmark=benchmark, policy=policy_names, run_id="s2-unified"),
                rounds=rounds,
                k_candidates=k_candidates,
                condition="full_sim",
            )
            shared_harness = res.final_harness.clone()
            shared_memory = res.final_memory.clone()

        # Evaluate final shared harness equally across every model (Appendix C.6)
        per_model_eval: dict[str, dict[str, float]] = {}
        for m in models:
            pol = str(m["policy"])
            ev_evo = m["evaluator"](shared_harness, evolve_task_ids, "evolve", f"shared-final-evo-{pol}")
            ev_ho = m["evaluator"](shared_harness, held_out_task_ids, "held_out", f"shared-final-ho-{pol}")
            per_model_eval[pol] = {
                "evolve": round(ev_evo.score, 2),
                "held_out": round(ev_ho.score, 2),
                "all": round(0.5 * (ev_evo.score + ev_ho.score), 2),
            }

        mean_evo = sum(v["evolve"] for v in per_model_eval.values()) / len(per_model_eval)
        mean_ho = sum(v["held_out"] for v in per_model_eval.values()) / len(per_model_eval)
        return {
            "mode": mode,
            "shared_harness": shared_harness,
            "shared_memory": shared_memory,
            "per_model": per_model_eval,
            "mean_evolve": round(mean_evo, 2),
            "mean_held_out": round(mean_ho, 2),
            "mean_all": round(0.5 * (mean_evo + mean_ho), 2),
        }

    def export_harness_to_registry(
        self,
        registry: CandidateRegistry,
        result: RSIRunResult,
        candidate_id: str,
        source_commit: str,
        evaluation_split: str = "dev",
        holdout_manifest_sha256: str | None = None,
        security_suite_passed: bool = True,
        invariant_violations: int = 0,
        rollback_tested: bool = True,
        operator_id: str = "operator:unapproved",
        operator_explicit_approval: bool = False,
        noninferiority_confirmatory_eligible: bool = False,
    ) -> tuple[CandidateManifest, Path, Any]:
        """Register an evolved Arm C harness + SIM pair in immutable CandidateRegistry (S6)."""
        artifact_payload = {
            "harness_sha256": result.final_harness.sha256(),
            "sim_sha256": result.final_memory.sha256(),
        }
        import hashlib
        artifact_digest = hashlib.sha256(
            json.dumps(artifact_payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
        ).hexdigest()

        manifest = make_candidate_manifest(
            candidate_id=candidate_id,
            arm="C",
            protocol_version="SPEC-014/SIM-CRSI-v1",
            source_commit=source_commit,
            base_checkpoint_digest=f"sha256:{result.seed_harness.sha256()}",
            artifact_digest=f"sha256:{artifact_digest}",
            rollback_target_digest=f"sha256:{result.seed_harness.sha256()}",
            evaluation_split=evaluation_split,
            holdout_manifest_sha256=holdout_manifest_sha256,
            metrics=result.to_summary_dict(),
            security_suite_passed=security_suite_passed,
            invariant_violations=invariant_violations,
            rollback_tested=rollback_tested,
        )
        dest = registry.register(manifest)
        decision = evaluate_promotion_gate(
            manifest=manifest,
            operator_id=operator_id,
            operator_explicit_approval=operator_explicit_approval,
            noninferiority_confirmatory_eligible=noninferiority_confirmatory_eligible,
        )
        return manifest, dest, decision
