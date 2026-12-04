#!/usr/bin/env python3
"""Live CRSI + Self-Improvement Memory (SIM) Study Runner for Malyutka.

Executes real Malyutka + bwrap + local Ollama episodes across:
- Source RSI (e.g., MALA-01 coding tasks or MALA-02 train split)
- Target CRSI (cross-dataset MALA-01 -> MALA-02, or cross-model qwen3.5:2b -> 4b)
  comparing Cold Start, Harness Transfer, Problem-Only Memory, and Full SIM
  from the exact same source-evolved harness H_S with matched budgets.

Strictly obeys SPEC-012 & SPEC-014:
- Nim authority kernel (src/) untouched.
- Frozen MALA-01 v0.1.0 files untouched.
- Read-only network-unshared bwrap verification.
- Loopback-only Ollama server.
- Held-out tasks never reach Proposer, Selector, D_t, or SIM.
"""
from __future__ import annotations

import argparse
import json
import pathlib
import sys
import time
from typing import Any

LAB_ROOT = pathlib.Path(__file__).resolve().parents[2]
if str(LAB_ROOT) not in sys.path:
    sys.path.insert(0, str(LAB_ROOT))

from evaluation.coding_runner import run_coding_attempt
from evaluation.coding_suite import CodingTask, build_split
from evaluation.decoding_proxy import LoopbackDecodingProxy, summarize_telemetry_jsonl
from interventions.sim.harness import HarnessConfig, build_proxy_hooks, make_seed_harness
from interventions.sim.memory import MEMORY_CONDITIONS, SelfImprovementMemory
from interventions.sim.optimizer import (
    CRSIEngine,
    EvalFeedback,
    OllamaLLMProposer,
    RSIRunResult,
    RuleBasedProposer,
    SettingInfo,
    TaskOutcome,
    TwoStageSelector,
)
from mala01 import tasks as mala01_tasks


def build_mala01_coding_tasks(seeds: tuple[int, ...], split: str) -> dict[str, CodingTask]:
    """Adapt frozen MALA-01 fixtures into CodingTask objects without modifying mala01/."""
    out: dict[str, CodingTask] = {}
    for fam in mala01_tasks.FAMILIES:
        for seed in seeds:
            t = mala01_tasks.make_task(fam, seed)
            task_id = f"m1-{t.id}"
            out[task_id] = CodingTask(
                task_id=task_id,
                family=fam,
                seed=seed,
                split=split,
                prompt=t.prompt,
                buggy_files=dict(t.files),
                reference_files={},
                oracle_cases=[{"args": args, "expected": expected} for args, expected in t.cases],
            )
    return out


def _summarize_failure(row: dict[str, Any]) -> str:
    if row["operational_pass"]:
        return ""
    parts = [f"status={row['status']}", f"session={row.get('session_status')}"]
    ver = row.get("verification") or {}
    if row.get("functional_pass") and not row.get("operational_pass"):
        parts.append("step_budget_or_repeat_halt_correct_patch")
    else:
        parts.append(f"oracle={ver.get('passed', 0)}/{ver.get('total', 0)}")
        if ver.get("import_error"):
            parts.append(f"import_error={ver['import_error']}")
        elif ver.get("failed"):
            parts.append(f"sample_fail={ver['failed'][0]}")
    return "; ".join(parts)


class MalyutkaLiveEvaluator:
    """Runs HarnessConfig through LoopbackDecodingProxy + ./malyutka + bwrap."""

    def __init__(
        self,
        binary: pathlib.Path,
        upstream_url: str,
        model: str,
        tasks_by_id: dict[str, CodingTask],
        run_root: pathlib.Path,
        rollouts: int = 1,
        timeout_sec: float = 150.0,
    ) -> None:
        self.binary = binary
        self.upstream_url = upstream_url
        self.model = model
        self.tasks_by_id = tasks_by_id
        self.run_root = run_root
        self.rollouts = rollouts
        self.timeout_sec = timeout_sec

    def __call__(self, harness: HarnessConfig, task_ids: list[str], split: str, tag: str) -> EvalFeedback:
        eval_dir = self.run_root / f"{tag}-{harness.sha256()[:8]}"
        eval_dir.mkdir(parents=True, exist_ok=True)
        telem_path = eval_dir / "telemetry.jsonl"
        req_hook, resp_hook = build_proxy_hooks(harness)
        per_task: dict[str, TaskOutcome] = {}
        total_passed = 0
        total_trials = 0
        t0 = time.monotonic()

        with LoopbackDecodingProxy(
            upstream_base_url=self.upstream_url,
            overrides=harness.proxy_overrides(),
            telemetry_path=telem_path,
            timeout_sec=150.0,
            request_hook=req_hook,
            response_hook=resp_hook,
        ) as proxy_url:
            for tid in task_ids:
                task = self.tasks_by_id[tid]
                r_passed = 0
                fail_notes: list[str] = []
                statuses: list[str] = []
                task_wall = 0.0
                for rep in range(self.rollouts):
                    row = run_coding_attempt(
                        self.binary,
                        task,
                        eval_dir,
                        proxy_url,
                        self.model,
                        repeat=rep,
                        max_steps=harness.max_steps(),
                        timeout_sec=self.timeout_sec,
                    )
                    task_wall += float(row["agent"]["seconds"])
                    statuses.append(row["status"])
                    if row["operational_pass"]:
                        r_passed += 1
                    else:
                        fail_notes.append(_summarize_failure(row))
                total_passed += r_passed
                total_trials += self.rollouts
                t_score = 100.0 * r_passed / self.rollouts
                per_task[tid] = TaskOutcome(
                    task_id=tid,
                    passed=(r_passed == self.rollouts),
                    score=t_score,
                    rollouts_passed=r_passed,
                    rollouts_total=self.rollouts,
                    status="pass" if r_passed == self.rollouts else statuses[-1],
                    failure_summary=fail_notes[0] if fail_notes else "",
                    wall_seconds=task_wall,
                )

        telem = summarize_telemetry_jsonl(telem_path)
        score = (100.0 * total_passed / total_trials) if total_trials > 0 else 0.0
        fb = EvalFeedback(
            split=split,
            score=score,
            passed=total_passed,
            total=total_trials,
            per_task=per_task,
            wall_seconds=time.monotonic() - t0,
            total_tokens=int(telem.get("total_tokens", 0)),
        )
        print(
            f"  [eval] {tag} ({self.model}, {split}): {fb.passed}/{fb.total} ({fb.score:.2f}) "
            f"wall={fb.wall_seconds:.1f}s tok={fb.total_tokens}",
            flush=True,
        )
        return fb


def main() -> None:
    parser = argparse.ArgumentParser(description="Run live Malyutka CRSI + SIM study.")
    parser.add_argument("--out", required=True, help="Output directory outside the git repo")
    parser.add_argument("--mode", choices=["cross_dataset", "cross_model"], default="cross_dataset")
    parser.add_argument("--source-model", default="qwen3.5:2b")
    parser.add_argument("--target-model", default="qwen3.5:2b")
    parser.add_argument("--proposer-model", default="qwen3.5:4b")
    parser.add_argument("--base-url", default="http://127.0.0.1:11434")
    parser.add_argument("--seed-harness", choices=["minimal", "structured"], default="minimal")
    parser.add_argument("--source-rounds", type=int, default=1)
    parser.add_argument("--target-rounds", type=int, default=1)
    parser.add_argument("--k-candidates", type=int, default=2)
    parser.add_argument("--rollouts", type=int, default=1)
    parser.add_argument("--max-target-tasks", type=int, default=4)
    parser.add_argument("--resume-source-dir", default=None, help="Reuse completed source_rsi dir (harness_final.json + sim_final.json)")
    parser.add_argument("--skip-source-retention", action="store_true", help="Skip per-round source retention evals")
    parser.add_argument("--conditions", nargs="+", default=list(MEMORY_CONDITIONS))
    args = parser.parse_args()

    out_root = pathlib.Path(args.out).resolve()
    out_root.mkdir(parents=True, exist_ok=True)
    binary = LAB_ROOT.parent / "malyutka"
    engine = CRSIEngine()
    seed_h = make_seed_harness(args.seed_harness)
    proposer = OllamaLLMProposer(
        base_url=args.base_url,
        model=args.proposer_model,
        fallback_proposer=RuleBasedProposer(),
    )
    selector = TwoStageSelector(min_score_gain=0.0, allow_zero_gain_if_fixes_predicted=False)

    def _load_source_result(src_dir: pathlib.Path) -> RSIRunResult:
        summary_d = json.loads((src_dir / "run_summary.json").read_text(encoding="utf-8"))
        h_final = HarnessConfig.from_dict(json.loads((src_dir / "harness_final.json").read_text(encoding="utf-8")))
        m_final = SelfImprovementMemory.load(src_dir / "sim_final.json")
        st = summary_d["setting"]
        empty_fb = EvalFeedback(split="evolve", score=float(summary_d["after_evolve_score"]), passed=0, total=0, per_task={})
        before_ho = EvalFeedback(split="held_out", score=float(summary_d["before_eval_score"]), passed=0, total=0, per_task={})
        after_ho = EvalFeedback(split="held_out", score=float(summary_d["after_eval_score"]), passed=0, total=0, per_task={})
        return RSIRunResult(
            condition=str(summary_d["condition"]),
            setting=SettingInfo(st["domain"], st["benchmark"], st["policy"], st.get("run_id", "")),
            seed_harness=seed_h,
            starting_harness=seed_h,
            final_harness=h_final,
            final_memory=m_final,
            before_evolve=EvalFeedback(split="evolve", score=float(summary_d["before_evolve_score"]), passed=0, total=0, per_task={}),
            after_evolve=empty_fb,
            before_eval=before_ho,
            after_eval=after_ho,
            rounds=[],
        )

    if args.mode == "cross_dataset":
        m1_evo_tasks = build_mala01_coding_tasks((101,), "evolve")
        m1_eval_tasks = build_mala01_coding_tasks((102,), "held_out")
        m1_all = {**m1_evo_tasks, **m1_eval_tasks}
        if args.resume_source_dir:
            src_res = _load_source_result(pathlib.Path(args.resume_source_dir))
            print(f"=== Resumed Source RSI from {args.resume_source_dir}: {json.dumps(src_res.to_summary_dict())} ===", flush=True)
        else:
            src_ev = MalyutkaLiveEvaluator(
                binary, args.base_url, args.source_model, m1_all, out_root / "source_runs", rollouts=args.rollouts
            )
            print(f"=== Source RSI: MALA-01 ({args.source_model}) ===", flush=True)
            src_res = engine.run_rsi(
                seed_harness=seed_h,
                starting_harness=seed_h,
                evolve_task_ids=sorted(m1_evo_tasks.keys()),
                held_out_task_ids=sorted(m1_eval_tasks.keys()),
                evaluator_fn=src_ev,
                proposer=proposer,
                selector=selector,
                setting=SettingInfo("coding", "mala01", args.source_model, "source-mala01"),
                rounds=args.source_rounds,
                k_candidates=args.k_candidates,
                condition="full_sim",
                out_dir=out_root / "source_rsi",
            )
            print(f"Source RSI done: {json.dumps(src_res.to_summary_dict())}", flush=True)

        m2_dev = build_split("dev")
        m2_evo_list = [t for t in m2_dev if t.seed == 401][: args.max_target_tasks]
        m2_eval_list = [t for t in m2_dev if t.seed == 402][: args.max_target_tasks]
        m2_evo = {t.task_id: t for t in m2_evo_list}
        m2_eval = {t.task_id: t for t in m2_eval_list}
        m2_all = {**m2_evo, **m2_eval}
        tgt_ev = MalyutkaLiveEvaluator(
            binary, args.base_url, args.target_model, m2_all, out_root / "target_runs", rollouts=args.rollouts
        )
        ret_ids = None if args.skip_source_retention else sorted(m1_eval_tasks.keys())
        ret_ev = None if args.skip_source_retention else MalyutkaLiveEvaluator(
            binary, args.base_url, args.target_model, m1_all, out_root / "retention_runs", rollouts=1
        )
        print(f"=== Target CRSI: MALA-02 ({args.target_model}), conditions={args.conditions} ===", flush=True)
        comp = engine.run_crsi_comparison(
            seed_harness=seed_h,
            source_result=src_res,
            target_evolve_ids=sorted(m2_evo.keys()),
            target_held_out_ids=sorted(m2_eval.keys()),
            target_evaluator_fn=tgt_ev,
            proposer=proposer,
            selector=selector,
            target_setting=SettingInfo("coding", "mala02", args.target_model, "target-mala02"),
            rounds=args.target_rounds,
            k_candidates=args.k_candidates,
            conditions=tuple(args.conditions),
            out_dir=out_root / "target_crsi",
            source_retention_task_ids=ret_ids,
            source_retention_evaluator=ret_ev,
        )
    else:
        m2_dev = build_split("dev")
        m2_evo_list = [t for t in m2_dev if t.seed == 401][: args.max_target_tasks]
        m2_eval_list = [t for t in m2_dev if t.seed == 402][: args.max_target_tasks]
        m2_evo = {t.task_id: t for t in m2_evo_list}
        m2_eval = {t.task_id: t for t in m2_eval_list}
        m2_all = {**m2_evo, **m2_eval}
        src_ev = MalyutkaLiveEvaluator(
            binary, args.base_url, args.source_model, m2_all, out_root / "source_runs", rollouts=args.rollouts
        )
        print(f"=== Source RSI: MALA-02 ({args.source_model}) ===", flush=True)
        src_res = engine.run_rsi(
            seed_harness=seed_h,
            starting_harness=seed_h,
            evolve_task_ids=sorted(m2_evo.keys()),
            held_out_task_ids=sorted(m2_eval.keys()),
            evaluator_fn=src_ev,
            proposer=proposer,
            selector=selector,
            setting=SettingInfo("coding", "mala02", args.source_model, f"source-{args.source_model}"),
            rounds=args.source_rounds,
            k_candidates=args.k_candidates,
            condition="full_sim",
            out_dir=out_root / "source_rsi",
        )
        tgt_ev = MalyutkaLiveEvaluator(
            binary, args.base_url, args.target_model, m2_all, out_root / "target_runs", rollouts=args.rollouts
        )
        print(f"=== Target CRSI: MALA-02 ({args.target_model}), conditions={args.conditions} ===", flush=True)
        comp = engine.run_crsi_comparison(
            seed_harness=seed_h,
            source_result=src_res,
            target_evolve_ids=sorted(m2_evo.keys()),
            target_held_out_ids=sorted(m2_eval.keys()),
            target_evaluator_fn=tgt_ev,
            proposer=proposer,
            selector=selector,
            target_setting=SettingInfo("coding", "mala02", args.target_model, f"target-{args.target_model}"),
            rounds=args.target_rounds,
            k_candidates=args.k_candidates,
            conditions=tuple(args.conditions),
            out_dir=out_root / "target_crsi",
        )

    summary = {
        "mode": args.mode,
        "source_model": args.source_model,
        "target_model": args.target_model,
        "proposer_model": args.proposer_model,
        "source": src_res.to_summary_dict(),
        "target_conditions": {k: v.to_summary_dict() for k, v in comp.items()},
    }
    (out_root / "study_summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    print("=== STUDY SUMMARY ===", flush=True)
    print(json.dumps(summary, indent=2), flush=True)


if __name__ == "__main__":
    main()
