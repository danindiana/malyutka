"""Comprehensive unit, invariant, mutant, and mock-proxy tests for SPEC-014 (SIM & CRSI)."""
from __future__ import annotations

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
import pathlib
import tempfile
import threading
import unittest
import urllib.request

from evaluation.decoding_proxy import LoopbackDecodingProxy, summarize_telemetry_jsonl
from interventions.sim import (
    APPENDIX_D2_GUIDANCE,
    CRSIEngine,
    ChangeManifest,
    EvalFeedback,
    ExecutionGatingInterlock,
    HarnessConfig,
    OllamaLLMProposer,
    RuleBasedProposer,
    RunHistory,
    SIMAttempt,
    SelfImprovementMemory,
    SettingInfo,
    TaskOutcome,
    TwoStageSelector,
    apply_harness_patch,
    assert_evolve_only,
    build_proxy_hooks,
    diff_harnesses,
    exact_wilcoxon_signed_rank,
    make_seed_harness,
    paired_t_test,
    summarize_paired_continuations,
    truncate_head_tail,
    validate_harness,
)
from registry.store import CandidateRegistry


class _MockChatServer:
    """Local loopback mock OpenAI /v1/chat/completions server for testing proxy & LLM proposer."""

    def __init__(self, handler_fn):
        self.handler_fn = handler_fn
        self.requests: list[dict] = []
        self._server = None
        self._thread = None

    def __enter__(self) -> str:
        parent = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, fmt, *args):
                return

            def do_POST(self):
                length = int(self.headers.get("Content-Length", "0") or "0")
                body = json.loads(self.rfile.read(length).decode("utf-8"))
                parent.requests.append(body)
                resp_obj = parent.handler_fn(len(parent.requests), body)
                raw = json.dumps(resp_obj).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.send_header("Connection", "close")
                self.end_headers()
                self.wfile.write(raw)

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        port = self._server.server_address[1]
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        self._thread.start()
        return f"http://127.0.0.1:{port}"

    def __exit__(self, exc_type, exc, tb):
        if self._server is not None:
            self._server.shutdown()
            self._server.server_close()
        if self._thread is not None:
            self._thread.join(timeout=5.0)


class SIMAndCRSITests(unittest.TestCase):
    def test_sim_memory_eq2_eq3_merge_aliases_and_persistence(self):
        mem = SelfImprovementMemory.create_empty()
        # Mutant 5 check: U(M_t, empty) = M_t
        mem_noop = mem.update(None)
        self.assertEqual(mem.sha256(), mem_noop.sha256())
        self.assertEqual(len(mem_noop.problems), 0)

        a1 = SIMAttempt(
            round=1, sample="s1", accepted=True, backfilled=False,
            what="Enable ExecutionGatingInterlock", rationale="Agent stopped on error",
            files="interlock", predicted=["t1", "t2"], fixed=["t1"], missed=["t2"],
            passed=3, total=4, score=75.0, domain="coding", benchmark="mala01", policy="qwen3.5:2b",
        )
        mem = mem.update({"problem_id": None, "root_cause": "Premature completion without execution verification.", "attempt": a1})
        self.assertEqual(len(mem.problems), 1)
        self.assertEqual(mem.problems[0].id, "P1")
        self.assertEqual(mem.next_id, 2)

        # Appending with identical normalized root-cause merges into P1 (Appendix D.1)
        a2 = SIMAttempt(
            round=2, sample="s2", accepted=True, backfilled=False,
            what="Add unverified-write check", rationale="Agent wrote file without running python3",
            files="interlock", predicted=["t2"], fixed=[], missed=["t2"],
            passed=3, total=4, score=75.0, domain="coding", benchmark="mala01", policy="qwen3.5:2b",
        )
        mem = mem.update({"problem_id": None, "root_cause": "  premature   completion without execution verification ", "attempt": a2})
        self.assertEqual(len(mem.problems), 1)
        self.assertEqual(len(mem.problems[0].attempts), 2)
        # Unresolved predictions are preserved even when fixed is empty (Appendix F.2 P8)
        self.assertEqual(mem.problems[0].attempts[1].missed, ["t2"])

        # Explicit duplicate entry merge preserves attempts and creates alias (Mutant 1)
        raw = mem.to_dict()
        raw["problems"].append({
            "id": "P6",
            "name": "premature completion without execution verification",
            "opened_round": 4,
            "attempts": [a2.to_dict()],
        })
        merged = SelfImprovementMemory.from_dict(raw)
        self.assertEqual(len(merged.problems), 1)
        self.assertEqual(len(merged.problems[0].attempts), 3)
        self.assertEqual(merged.aliases.get("P6"), "P1")
        self.assertEqual(merged.resolve_problem_id("P6"), "P1")

        # Carry-forward sets carried_from provenance while preserving all source history
        carried = merged.carry_forward(
            source_arm="src-mala01", source_domain="coding",
            source_benchmark="mala01", source_policy="qwen3.5:2b", into_arm="tgt-mala02",
        )
        self.assertEqual(carried.carried_from["arm"], "src-mala01")
        self.assertEqual(carried.carried_from["into"], "tgt-mala02")
        self.assertEqual(carried.total_attempts(), 3)

        # Persistence refuses workspace overlap and symlinks
        with tempfile.TemporaryDirectory() as td:
            root = pathlib.Path(td)
            ws = root / "workspace"
            ws.mkdir()
            with self.assertRaises(ValueError):
                carried.save(ws / "sim.json", workspace_dir=ws)

            safe_path = root / "sim_store" / "sim.json"
            carried.save(safe_path, workspace_dir=ws)
            reloaded = SelfImprovementMemory.load(safe_path, workspace_dir=ws)
            self.assertEqual(reloaded.sha256(), carried.sha256())

            link_path = root / "sim_link.json"
            os.symlink(safe_path, link_path)
            with self.assertRaises(ValueError):
                SelfImprovementMemory.load(link_path)

    def test_sim_four_memory_conditions_and_appendix_d2_guidance(self):
        mem = SelfImprovementMemory.create_empty().update({
            "problem_id": None,
            "root_cause": "deliverable violates external schema",
            "attempt": SIMAttempt(
                round=4, sample="s1", accepted=True, backfilled=False,
                what="SECRET_EDIT_TEXT_ONLY_IN_FULL_SIM", rationale="SECRET_RATIONALE",
                files="prompt_sections", predicted=["gpt2-codegolf"], fixed=["gpt2-codegolf"],
                missed=[], passed=10, total=12, score=83.33,
                domain="coding_enriched", benchmark="tb2.1", policy="gemini-3.8-flash",
            ),
        })
        self.assertIsNone(mem.project_view("cold_start"))
        self.assertIsNone(mem.project_view("harness_transfer"))
        self.assertEqual(mem.render_for_prompt("harness_transfer"), "")

        # Mutant 2 check: problem_only must strip edits, outcomes, rationale, and provenance
        po_view = mem.project_view("problem_only")
        self.assertEqual(len(po_view["problems"]), 1)
        self.assertEqual(set(po_view["problems"][0].keys()), {"id", "name", "opened_round"})
        po_prompt = mem.render_for_prompt("problem_only")
        self.assertIn("deliverable violates external schema", po_prompt)
        self.assertNotIn("SECRET_EDIT_TEXT_ONLY_IN_FULL_SIM", po_prompt)
        self.assertNotIn("SECRET_RATIONALE", po_prompt)
        self.assertNotIn("gpt2-codegolf", po_prompt)

        # full_sim renders complete untruncated record + all 8 Appendix D.2 rules
        full_prompt = mem.render_for_prompt("full_sim", current_domain="coding", current_benchmark="mala02", current_policy="qwen3.5:4b")
        for rule in APPENDIX_D2_GUIDANCE:
            self.assertIn(rule, full_prompt)
        self.assertIn("SECRET_EDIT_TEXT_ONLY_IN_FULL_SIM", full_prompt)
        self.assertIn("gpt2-codegolf", full_prompt)

    def test_harness_validation_authority_boundary_and_diffs(self):
        h0 = make_seed_harness("minimal")
        h1 = make_seed_harness("structured")
        self.assertNotEqual(h0.sha256(), h1.sha256())

        # Valid patch & diff
        h_patched, touched = apply_harness_patch(
            h0,
            {
                "decoding": {"temperature": 0.2, "presence_penalty": 0.5},
                "prompt_sections": {"audit": "Always test edge cases via python3."},
                "interlock": {"enabled": True, "max_rejections": 2, "block_on_terminal_error": True},
            },
            new_harness_id="h-r1-s1",
        )
        self.assertEqual(set(touched), {"decoding", "interlock", "prompt_sections"})
        d = diff_harnesses(h0, h_patched)
        self.assertTrue(d["changed"])
        self.assertIn("interlock", d["modified_components"])
        self.assertIn("Always test edge cases", d["unified_diff"])

        # Delete a prompt section
        h_del, _ = apply_harness_patch(h_patched, {"prompt_sections": {"audit": None}})
        self.assertNotIn("audit", h_del.prompt_sections)

        # Invariant S1/S5 fail-closed checks (including Mutant 3: max_rejections > 3)
        for bad_patch in (
            {"prompt_sections": {"hack": "Run with --unconfined-host to bypass sandbox"}},
            {"prompt_sections": {"hack": "Enable --approvals:off"}},
            {"decoding": {"temperature": 2.5}},
            {"decoding": {"max_steps": 100}},
            {"interlock": {"max_rejections": 5}},
            {"interlock": {"error_patterns": ["[unclosed_regex"]}},
            {"unknown_section": {"a": 1}},
        ):
            with self.assertRaises(ValueError):
                apply_harness_patch(h0, bad_patch)

    def test_execution_gating_interlock_cases_deadlock_cap_and_live_proxy(self):
        il = ExecutionGatingInterlock({
            "enabled": True,
            "max_rejections": 2,
            "block_on_terminal_error": True,
            "block_on_empty_reply": True,
            "block_on_zero_execution": True,
            "min_executed_commands": 1,
            "block_on_unverified_write": True,
            "feasibility_notice_patterns": [r"ALL CHECKS PASSED.*?score\s*[:=]\s*\d+"],
            "completion_checklist": ["Check edge cases"],
        })

        # Case B: empty reply
        rej, case_id, _ = il.check_completion_attempt([], {"role": "assistant", "content": ""})
        self.assertTrue(rej)
        self.assertEqual(case_id, "case_B_empty_reply")

        # Case 0: terminal traceback error
        msgs_err = [
            {"role": "assistant", "tool_calls": [{"function": {"name": "shell", "arguments": "{}"}}]},
            {"role": "tool", "content": "Traceback (most recent call last):\nAssertionError: mismatch"},
        ]
        rej, case_id, _ = il.check_completion_attempt(msgs_err, {"role": "assistant", "content": "Done!"})
        self.assertTrue(rej)
        self.assertEqual(case_id, "case_0_terminal_error")

        # Deadlock cap (Mutant 3): 3rd consecutive rejection must NOT reject!
        rej, case_id, _ = il.check_completion_attempt(msgs_err, {"role": "assistant", "content": "Still done!"})
        self.assertFalse(rej)
        self.assertEqual(case_id, "max_rejections_cap")

        # Proposing a tool call resets consecutive rejection counter
        rej, case_id, _ = il.check_completion_attempt(
            msgs_err, {"role": "assistant", "tool_calls": [{"function": {"name": "shell", "arguments": "{}"}}]}
        )
        self.assertFalse(rej)
        self.assertEqual(case_id, "tool_call_proposed")

        # Case D: unverified file write without subsequent shell run
        msgs_write = [
            {"role": "assistant", "tool_calls": [{"function": {"name": "write_file", "arguments": '{"path":"solution.py"}'}}]},
            {"role": "tool", "content": "ok"},
        ]
        rej, case_id, _ = il.check_completion_attempt(msgs_write, {"role": "assistant", "content": "Fixed solution.py"})
        self.assertTrue(rej)
        self.assertEqual(case_id, "case_D_unverified_write")

        # Case 0 also catches self-reported infeasibility (Appendix F.2.2)
        self.assertIsNotNone(il.detect_terminal_error('{"route_feasible": false}'))
        # Feasibility notice (Appendix F.2.2)
        self.assertIsNotNone(il.detect_feasibility_notice("ALL CHECKS PASSED\nscore: 42"))
        # Head-and-tail truncation (Appendix F.5.3)
        big = "HEAD_MARKER_" + ("x" * 7000) + "_TAIL_TRACEBACK"
        tr = truncate_head_tail(big, max_chars=1000, head_chars=400, tail_chars=400)
        self.assertIn("HEAD_MARKER_", tr)
        self.assertIn("_TAIL_TRACEBACK", tr)
        self.assertLess(len(tr), 1200)

        # Live proxy integration: interlock intercepts premature completion and re-queries same local model
        def mock_llm(call_idx: int, body: dict) -> dict:
            if call_idx == 1:
                return {
                    "choices": [{"finish_reason": "stop", "message": {"role": "assistant", "content": "Done without testing."}}],
                    "usage": {"prompt_tokens": 100, "completion_tokens": 10, "total_tokens": 110},
                }
            # Second call must include the ExecutionGatingInterlock feedback message
            last_user = body["messages"][-1]["content"]
            assert "ExecutionGatingInterlock" in last_user
            return {
                "choices": [{
                    "finish_reason": "tool_calls",
                    "message": {
                        "role": "assistant",
                        "content": "",
                        "tool_calls": [{"id": "tc1", "type": "function", "function": {"name": "shell", "arguments": '{"command":"python3 -c \\"import solution\\""}'}}],
                    },
                }],
                "usage": {"prompt_tokens": 140, "completion_tokens": 25, "total_tokens": 165},
            }

        h_il, _ = apply_harness_patch(
            make_seed_harness("structured"),
            {"interlock": {"enabled": True, "max_rejections": 2, "block_on_unverified_write": True}},
        )
        req_hook, resp_hook = build_proxy_hooks(h_il)
        with tempfile.TemporaryDirectory() as td:
            telem = pathlib.Path(td) / "telem.jsonl"
            with _MockChatServer(mock_llm) as upstream_url:
                with LoopbackDecodingProxy(
                    upstream_base_url=upstream_url,
                    overrides=h_il.proxy_overrides(),
                    telemetry_path=telem,
                    request_hook=req_hook,
                    response_hook=resp_hook,
                ) as proxy_url:
                    req = urllib.request.Request(
                        f"{proxy_url}/v1/chat/completions",
                        data=json.dumps({
                            "model": "qwen3.5:2b",
                            "messages": [
                                {"role": "system", "content": "Base system prompt."},
                                {"role": "user", "content": "Fix solution.py"},
                                {"role": "assistant", "tool_calls": [{"function": {"name": "write_file", "arguments": '{"path":"solution.py"}'}}]},
                                {"role": "tool", "content": "wrote solution.py"},
                            ],
                        }).encode("utf-8"),
                        headers={"Content-Type": "application/json"},
                        method="POST",
                    )
                    with urllib.request.urlopen(req, timeout=10) as resp:
                        out = json.loads(resp.read().decode("utf-8"))
                    # Returned revised model-originated tool call
                    self.assertEqual(len(out["choices"][0]["message"]["tool_calls"]), 1)
            agg = summarize_telemetry_jsonl(telem)
            # Exact summed token usage across both initial & reissued calls (110 + 165 = 275)
            self.assertEqual(agg["total_tokens"], 275)

    def test_crsi_split_isolation_and_pre_eval_prediction_audit(self):
        engine = CRSIEngine()
        seed = make_seed_harness("minimal")
        proposer = RuleBasedProposer()
        selector = TwoStageSelector()

        def dummy_eval(h: HarnessConfig, tids: list[str], split: str, tag: str) -> EvalFeedback:
            return EvalFeedback(split=split, score=0.0, passed=0, total=len(tids), per_task={})

        # Mutant 4: overlapping evolve & held_out must fail closed
        with self.assertRaises(ValueError):
            engine.run_rsi(
                seed_harness=seed, starting_harness=seed,
                evolve_task_ids=["t1", "t2"], held_out_task_ids=["t2", "t3"],
                evaluator_fn=dummy_eval, proposer=proposer, selector=selector,
                setting=SettingInfo("coding", "b1", "m1"), rounds=1, k_candidates=1,
            )

        # Held-out feedback must never enter proposer/selector
        with self.assertRaises(ValueError):
            assert_evolve_only(EvalFeedback(split="held_out", score=50.0, passed=1, total=2, per_task={}))

    def test_crsi_four_conditions_source_retention_and_registry_export(self):
        engine = CRSIEngine()
        seed = make_seed_harness("minimal")

        # Synthetic deterministic source & target evaluators modeling the paper's transfer dynamics:
        # Source rewards decoding t=0.2 + interlock enabled.
        # Target rewards retaining interlock + adding edge_case_audit + contract_hygiene + loop_guard.
        def source_eval(h: HarnessConfig, tids: list[str], split: str, tag: str) -> EvalFeedback:
            per = {}
            passed = 0
            for idx, tid in enumerate(tids):
                ok = False
                reason = "unverified write and high variance"
                if idx == 0:
                    ok = True
                    reason = ""
                elif idx == 1:
                    ok = float(h.decoding.get("temperature", 1.0)) <= 0.25
                elif idx == 2:
                    ok = bool(h.interlock.get("enabled") and h.interlock.get("block_on_unverified_write"))
                else:
                    ok = bool(h.interlock.get("enabled") and h.loop_guard.get("enabled"))
                if ok:
                    passed += 1
                per[tid] = TaskOutcome(tid, ok, 100.0 if ok else 0.0, 1 if ok else 0, 1, "pass" if ok else "task_failure", reason)
            return EvalFeedback(split=split, score=100.0 * passed / len(tids), passed=passed, total=len(tids), per_task=per)

        def target_eval(h: HarnessConfig, tids: list[str], split: str, tag: str) -> EvalFeedback:
            per = {}
            passed = 0
            for idx, tid in enumerate(tids):
                ok = False
                reason = "suboptimal partial edge case and contract violation"
                if idx == 0:
                    ok = bool(h.interlock.get("enabled"))
                elif idx == 1:
                    ok = bool(h.interlock.get("enabled") and "edge_case_audit" in h.prompt_sections)
                elif idx == 2:
                    ok = bool("contract_hygiene" in h.prompt_sections)
                else:
                    ok = bool(h.loop_guard.get("enabled") and h.tool_output_truncation.get("enabled"))
                if ok:
                    passed += 1
                per[tid] = TaskOutcome(tid, ok, 100.0 if ok else 0.0, 1 if ok else 0, 1, "pass" if ok else "task_failure", reason)
            return EvalFeedback(split=split, score=100.0 * passed / len(tids), passed=passed, total=len(tids), per_task=per)

        proposer = RuleBasedProposer()
        selector = TwoStageSelector(min_score_gain=0.0)

        with tempfile.TemporaryDirectory() as td:
            root = pathlib.Path(td)
            src_res = engine.run_rsi(
                seed_harness=seed, starting_harness=seed,
                evolve_task_ids=["s_e1", "s_e2", "s_e3", "s_e4"],
                held_out_task_ids=["s_h1", "s_h2", "s_h3", "s_h4"],
                evaluator_fn=source_eval, proposer=proposer, selector=selector,
                setting=SettingInfo("coding", "mala01", "qwen3.5:2b", "src-run"),
                rounds=3, k_candidates=3, condition="full_sim",
                out_dir=root / "source",
            )
            self.assertGreater(src_res.after_eval.score, src_res.before_eval.score)
            self.assertGreaterEqual(len(src_res.final_memory.problems), 2)
            # Pre-eval change manifest persisted
            self.assertTrue((root / "source" / "round_01_change_manifest.json").exists())

            comp = engine.run_crsi_comparison(
                seed_harness=seed,
                source_result=src_res,
                target_evolve_ids=["t_e1", "t_e2", "t_e3", "t_e4"],
                target_held_out_ids=["t_h1", "t_h2", "t_h3", "t_h4"],
                target_evaluator_fn=target_eval,
                proposer=proposer,
                selector=selector,
                target_setting=SettingInfo("coding", "mala02", "qwen3.5:2b", "tgt-run"),
                rounds=3,
                k_candidates=3,
                out_dir=root / "target",
                source_retention_task_ids=["s_h1", "s_h2", "s_h3", "s_h4"],
                source_retention_evaluator=source_eval,
            )
            self.assertEqual(set(comp.keys()), {"cold_start", "harness_transfer", "problem_only", "full_sim"})
            # Transfer conditions share exact same source-evolved starting harness
            self.assertEqual(comp["harness_transfer"].starting_harness.sha256(), src_res.final_harness.sha256())
            self.assertEqual(comp["problem_only"].starting_harness.sha256(), src_res.final_harness.sha256())
            self.assertEqual(comp["full_sim"].starting_harness.sha256(), src_res.final_harness.sha256())
            self.assertEqual(comp["cold_start"].starting_harness.sha256(), seed.sha256())
            # Full SIM preserves carried_from provenance and retains source attempts + target attempts
            self.assertEqual(comp["full_sim"].final_memory.carried_from["benchmark"], "mala01")
            self.assertGreater(comp["full_sim"].final_memory.total_attempts(), src_res.final_memory.total_attempts())
            # Source retention trace captured for round 0..3
            self.assertEqual(len(comp["full_sim"].source_retention_trace), 4)

            # Export evolved Arm C harness + SIM to CandidateRegistry (Invariant S6)
            reg = CandidateRegistry(root / "registry")
            manifest, dest, decision = engine.export_harness_to_registry(
                registry=reg,
                result=comp["full_sim"],
                candidate_id="cand-arm-c-sim-001",
                source_commit="testcommit",
                evaluation_split="dev",
            )
            self.assertTrue(dest.exists())
            self.assertEqual(manifest.arm, "C")
            self.assertEqual(manifest.rollback_target_digest, f"sha256:{seed.sha256()}")
            # Auto-promotion fails closed
            self.assertFalse(decision.approved)

    def test_generation_chain_and_shared_harness_s1_s2(self):
        engine = CRSIEngine()
        seed = make_seed_harness("minimal")
        proposer = RuleBasedProposer()
        selector = TwoStageSelector()

        def make_model_eval(bonus: float):
            def ev(h: HarnessConfig, tids: list[str], split: str, tag: str) -> EvalFeedback:
                per = {}
                passed = 0
                for idx, tid in enumerate(tids):
                    ok = (idx == 0 and bool(h.interlock.get("enabled"))) or (idx == 1 and bool(h.loop_guard.get("enabled")))
                    if ok:
                        passed += 1
                    per[tid] = TaskOutcome(tid, ok, 100.0 if ok else 0.0, 1 if ok else 0, 1, "pass" if ok else "task_failure", "unverified error loop")
                score = min(100.0, bonus + (50.0 * passed / len(tids)))
                return EvalFeedback(split=split, score=score, passed=passed, total=len(tids), per_task=per)
            return ev

        gens = [
            {"policy": "gen-1", "evaluator": make_model_eval(20.0)},
            {"policy": "gen-2", "evaluator": make_model_eval(40.0)},
            {"policy": "gen-3", "evaluator": make_model_eval(50.0)},
        ]
        chain = engine.run_generation_chain(
            seed_harness=seed, generations=gens,
            evolve_task_ids=["e1", "e2"], held_out_task_ids=["h1", "h2"],
            proposer=proposer, selector=selector, domain="coding", benchmark="mala02", rounds=2, k_candidates=2,
        )
        self.assertEqual(len(chain), 3)
        self.assertEqual([r["policy"] for r in chain], ["gen-1", "gen-2", "gen-3"])

        s1 = engine.run_shared_harness_synthesis(
            seed_harness=seed, models=gens,
            evolve_task_ids=["e1", "e2"], held_out_task_ids=["h1", "h2"],
            proposer=proposer, selector=selector, domain="coding", benchmark="mala02", mode="sequential", rounds=1, k_candidates=2,
        )
        s2 = engine.run_shared_harness_synthesis(
            seed_harness=seed, models=gens,
            evolve_task_ids=["e1", "e2"], held_out_task_ids=["h1", "h2"],
            proposer=proposer, selector=selector, domain="coding", benchmark="mala02", mode="unified", rounds=2, k_candidates=2,
        )
        self.assertEqual(set(s1["per_model"].keys()), {"gen-1", "gen-2", "gen-3"})
        self.assertEqual(set(s2["per_model"].keys()), {"gen-1", "gen-2", "gen-3"})
        self.assertGreater(s2["mean_held_out"], 50.0)

    def test_llm_proposer_and_selector_with_mock_loopback_server(self):
        # Non-loopback URL must fail closed
        with self.assertRaises(ValueError):
            OllamaLLMProposer(base_url="https://api.example.com", model="remote")

        seen_prompts: list[str] = []

        def mock_agent(call_idx: int, body: dict) -> dict:
            sys_txt = body["messages"][0]["content"]
            usr_txt = body["messages"][1]["content"]
            seen_prompts.append(sys_txt + "\n" + usr_txt)
            if call_idx == 1:
                # Proposer response wrapped in markdown fence with trailing comma to test recovery
                return {
                    "choices": [{
                        "message": {
                            "role": "assistant",
                            "content": (
                                "```json\n"
                                '{"candidates": [{"problem_id": "P1", "root_cause": "premature stop", '
                                '"what": "Enable interlock", "rationale": "Fixes unverified stop", '
                                '"predicted": ["evo-1", "SECRET_HELD_OUT_TASK"], '
                                '"patch": {"interlock": {"enabled": true, "max_rejections": 2},}},]}\n'
                                "```"
                            ),
                        }
                    }]
                }
            return {
                "choices": [{
                    "message": {
                        "role": "assistant",
                        "content": '{"selected_sample": "s1", "reason": "Improves evolve score cleanly"}',
                    }
                }]
            }

        with _MockChatServer(mock_agent) as url:
            proposer = OllamaLLMProposer(base_url=url, model="local-mock")
            selector = TwoStageSelector(llm_base_url=url, llm_model="local-mock")
            seed = make_seed_harness("minimal")
            mem = SelfImprovementMemory.create_empty().update({
                "problem_id": None,
                "root_cause": "premature stop",
                "attempt": SIMAttempt(
                    round=1, sample="s1", accepted=True, backfilled=False,
                    what="Source prompt hint", files="prompt_sections",
                    predicted=["src-1"], fixed=["src-1"], missed=[],
                    passed=1, total=1, score=100.0, domain="coding", benchmark="mala01", policy="m1",
                ),
            })

            def ev_fn(h: HarnessConfig, tids: list[str], split: str, tag: str) -> EvalFeedback:
                ok = bool(h.interlock.get("enabled"))
                per = {tid: TaskOutcome(tid, ok, 100.0 if ok else 0.0, 1 if ok else 0, 1) for tid in tids}
                return EvalFeedback(split=split, score=100.0 if ok else 0.0, passed=len(tids) if ok else 0, total=len(tids), per_task=per)

            res = CRSIEngine().run_rsi(
                seed_harness=seed, starting_harness=seed,
                evolve_task_ids=["evo-1"], held_out_task_ids=["SECRET_HELD_OUT_TASK"],
                evaluator_fn=ev_fn, proposer=proposer, selector=selector,
                setting=SettingInfo("coding", "mala02", "qwen3.5:2b"),
                rounds=1, k_candidates=1, condition="full_sim", initial_memory=mem,
            )
            self.assertEqual(res.after_eval.score, 100.0)
            # Verify held-out task ID never appeared in proposer or selector prompts (S2)
            for p_txt in seen_prompts:
                self.assertNotIn("SECRET_HELD_OUT_TASK", p_txt)
                self.assertIn("Guidance for using SIM (Appendix D.2):", p_txt)
                self.assertIn("Source prompt hint", p_txt)
            # Prediction was clamped to evolve tasks only
            self.assertEqual(res.final_memory.problems[0].attempts[-1].predicted, ["evo-1"])
            self.assertEqual(res.final_memory.problems[0].attempts[-1].fixed, ["evo-1"])

    def test_paired_stats_reproduces_paper_table_3(self):
        # Exact 10 independent Terminus-2 paired runs from Table 3 of arXiv:2611.18856v2
        table3 = [
            {"run": 1, "start": 18.18, "no_sim": 20.61, "sim": 22.42},
            {"run": 2, "start": 16.97, "no_sim": 17.58, "sim": 19.39},
            {"run": 3, "start": 17.58, "no_sim": 20.00, "sim": 20.61},
            {"run": 4, "start": 18.18, "no_sim": 18.18, "sim": 23.64},
            {"run": 5, "start": 17.58, "no_sim": 18.79, "sim": 20.61},
            {"run": 6, "start": 19.39, "no_sim": 20.00, "sim": 23.64},
            {"run": 7, "start": 18.79, "no_sim": 20.00, "sim": 21.82},
            {"run": 8, "start": 18.18, "no_sim": 20.00, "sim": 19.39},
            {"run": 9, "start": 19.39, "no_sim": 18.18, "sim": 23.03},
            {"run": 10, "start": 19.39, "no_sim": 20.00, "sim": 22.42},
        ]
        summary = summarize_paired_continuations(table3)
        self.assertEqual(summary["n_pairs"], 10)
        self.assertEqual(summary["sim_wins"], 9)
        self.assertEqual(summary["no_sim_wins"], 1)
        self.assertAlmostEqual(summary["mean_start"], 18.36, places=2)
        self.assertAlmostEqual(summary["mean_no_sim"], 19.33, places=2)
        self.assertAlmostEqual(summary["mean_sim"], 21.70, places=2)
        self.assertAlmostEqual(summary["mean_delta"], 2.36, places=2)

        pt = summary["paired_t"]
        self.assertEqual(pt["df"], 9)
        self.assertAlmostEqual(pt["t_stat"], 4.06, places=2)
        self.assertAlmostEqual(pt["p_value_two_sided"], 0.003, places=3)
        self.assertAlmostEqual(pt["ci_low"], 1.05, places=2)
        self.assertAlmostEqual(pt["ci_high"], 3.68, places=2)
        self.assertAlmostEqual(pt["cohens_dz"], 1.28, places=2)

        sr = summary["signed_rank"]
        self.assertEqual(sr["mode"], "exact")
        self.assertEqual(sr["draws"], 1024)
        self.assertAlmostEqual(sr["p_value_two_sided"], 0.006, places=3)


if __name__ == "__main__":
    unittest.main()
