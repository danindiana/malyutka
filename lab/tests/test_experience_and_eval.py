"""Tests for M2/M3 experience sidecar, replay, metrics, stats, economics, and holdout."""
import json
import os
import pathlib
import tempfile
import unittest

from evaluation.economics import (
    break_even_episodes,
    cost_per_verified_success,
    expected_net_utility,
)
from evaluation.holdout import (
    assert_split_disjointness,
    create_sealed_holdout_manifest,
    verify_holdout_manifest,
)
from evaluation.metrics import accuracy_cost_curve, classify_failure, empirical_reach, summarize_attempts
from evaluation.stats import (
    cluster_bootstrap_ci,
    noninferiority_check,
    paired_permutation_test,
    task_level_paired_differences,
)
from experience.ingest import append_experience_jsonl, ingest_mala01_attempt, read_experience_jsonl
from experience.replay import (
    ReplayState,
    capture_workspace_snapshot,
    fork_replay_state,
    restore_workspace_snapshot,
)
from experience.schema import (
    EXPERIENCE_SCHEMA,
    PRIVILEGED_FEEDBACK_SCHEMA,
    PrivilegedFeedbackRecord,
    assert_no_privileged_leakage,
    build_assistant_loss_mask,
    validate_experience_record,
    validate_privileged_chronology,
    verify_token_prefix_roundtrip,
)


def _write_fake_attempt(root: pathlib.Path, status: str = "pass") -> tuple[pathlib.Path, dict]:
    att = root / "clamp-101-r000"
    ws = att / "workspace"
    ws.mkdir(parents=True)
    (ws / "solution.py").write_text("def solve(v): return max(-2, min(7, v))\n", encoding="utf-8")
    (att / "fixture.json").write_text(
        json.dumps({"id": "clamp-101", "files": {"solution.py": "abc"}, "oracle_case_count": 24}),
        encoding="utf-8",
    )
    traj = {
        "schema": "trajectory/1",
        "run": "9M14-test",
        "parent": "",
        "meta": {"model": "tiny", "provider": "ollama", "status": "answered"},
        "messages": [
            {"role": "system", "content": "sys"},
            {"role": "user", "content": "fix solution.py"},
            {"role": "assistant", "content": "done"},
        ],
        "actions": [],
        "stats": {
            "messages": 3, "toolCalls": 0, "actions": 0,
            "completed": 0, "failed": 0, "denied": 0, "unresolved": 0,
            "estimatedTokens": 42,
        },
    }
    (att / "trajectory.json").write_text(json.dumps(traj), encoding="utf-8")
    res = {
        "task": "clamp-101", "family": "clamp", "repeat": 0,
        "model": "tiny", "provider": "ollama", "run": "9M14-test",
        "session_status": "answered",
        "evaluable": True,
        "operational_pass": status == "pass",
        "functional_pass": status == "pass",
        "status": status,
        "agent": {"code": 0, "seconds": 1.2, "timeout": False},
        "verification": {"passed": 24 if status == "pass" else 0, "total": 24, "seconds": 0.2},
        "trajectory": traj["stats"],
    }
    (att / "result.json").write_text(json.dumps(res), encoding="utf-8")
    manifest = {
        "protocol": "MALA-01 v0.1.0",
        "config": {"max_steps": 16, "timeout": 600},
        "profile": {
            "checkpoint": "sha256:deadbeef",
            "chat_template": "tmpl",
            "inference_parameters": {"temperature": 1.0},
            "local_no_forwarding": True,
        },
    }
    return att, manifest


class ExperienceAndEvaluationTests(unittest.TestCase):
    def test_loss_mask_and_roundtrip_verification(self):
        mask = build_assistant_loss_mask([("system", 4), ("user", 3), ("assistant", 5), ("tool", 2), ("assistant", 3)])
        self.assertEqual(mask, [0] * 7 + [1] * 5 + [0] * 2 + [1] * 3)
        res = verify_token_prefix_roundtrip(
            prompt_token_ids=[1, 2, 3, 4],
            sampled_token_ids=[10, 11, 12],
            assistant_loss_mask=[0, 0, 0, 0, 1, 1, 1],
            decode_fn=lambda ids: " ".join(str(x) for x in ids),
            encode_fn=lambda s: [int(x) for x in s.split()],
        )
        self.assertTrue(res["reencode_exact"])
        self.assertEqual(res["eligible_loss_tokens"], 3)
        with self.assertRaises(ValueError):
            verify_token_prefix_roundtrip([1, 2], [3], [1, 0, 1])  # prompt mask bit 1 forbidden

    def test_ingest_append_and_holdout_ineligibility(self):
        with tempfile.TemporaryDirectory() as td:
            root = pathlib.Path(td)
            att, manifest = _write_fake_attempt(root)
            rec_dev = ingest_mala01_attempt(att, manifest, "exp-1", "78296a8", split="dev")
            self.assertEqual(rec_dev.schema, EXPERIENCE_SCHEMA)
            self.assertTrue(rec_dev.eligibility["eligible_for_training"])
            self.assertIsNone(rec_dev.sampled_token_ids)

            sidecar = root / "experience.jsonl"
            append_experience_jsonl(sidecar, rec_dev)
            loaded = read_experience_jsonl(sidecar)
            self.assertEqual(len(loaded), 1)

            rec_hold = ingest_mala01_attempt(att, manifest, "exp-1", "78296a8", split="holdout_sealed")
            self.assertFalse(rec_hold.eligibility["eligible_for_training"])

            # Mutating holdout record to eligible must fail closed.
            bad = rec_hold.to_dict()
            bad["eligibility"]["eligible_for_training"] = True
            with self.assertRaises(ValueError):
                validate_experience_record(bad)

            # Symlink sidecar append must fail closed.
            sym = root / "link.jsonl"
            os.symlink(sidecar, sym)
            with self.assertRaises(ValueError):
                append_experience_jsonl(sym, rec_dev)

    def test_privileged_chronology_and_leakage_guard(self):
        with tempfile.TemporaryDirectory() as td:
            att, manifest = _write_fake_attempt(pathlib.Path(td))
            rec = ingest_mala01_attempt(att, manifest, "exp-1", "78296a8", split="train")
            good_fb = PrivilegedFeedbackRecord(
                schema=PRIVILEGED_FEEDBACK_SCHEMA,
                experiment_id="exp-1", run_id=rec.run_id, task_id=rec.task_id,
                target_turn_index=1, available_at_step=2, available_at_utc="2026-12-02T20:00:00Z",
                feedback_kind="test_oracle", content="SECRET_ORACLE_ANSWER=42",
                source_oracle_digest="sha256:1234",
            )
            validate_privileged_chronology(good_fb, total_turns=3)
            assert_no_privileged_leakage(rec, [good_fb], forbidden_markers=["ORACLE_SECRET"])

            bad_chrono = PrivilegedFeedbackRecord(
                schema=PRIVILEGED_FEEDBACK_SCHEMA,
                experiment_id="exp-1", run_id=rec.run_id, task_id=rec.task_id,
                target_turn_index=2, available_at_step=1, available_at_utc="2026-12-02T20:00:00Z",
                feedback_kind="test_oracle", content="x", source_oracle_digest="sha256:1234",
            )
            with self.assertRaises(ValueError):
                validate_privileged_chronology(bad_chrono, total_turns=3)

            leaked_fb = PrivilegedFeedbackRecord(
                schema=PRIVILEGED_FEEDBACK_SCHEMA,
                experiment_id="exp-1", run_id=rec.run_id, task_id=rec.task_id,
                target_turn_index=1, available_at_step=2, available_at_utc="2026-12-02T20:00:00Z",
                feedback_kind="reference_solution", content="fix solution.py",
                source_oracle_digest="sha256:1234",
            )
            with self.assertRaises(ValueError):
                assert_no_privileged_leakage(rec, [leaked_fb])

    def test_workspace_snapshot_and_counterfactual_fork(self):
        with tempfile.TemporaryDirectory() as td:
            root = pathlib.Path(td)
            ws = root / "ws"
            ws.mkdir()
            (ws / "solution.py").write_text("x = 1\n", encoding="utf-8")
            snap = capture_workspace_snapshot(ws)
            restored = restore_workspace_snapshot(snap, root / "clone1")
            self.assertEqual((restored / "solution.py").read_text(), "x = 1\n")

            state = ReplayState(
                state_id="s1", task_id="clamp-101", turn_index=1,
                prefix_messages=({"role": "user", "content": "hi"},),
                workspace_snapshot=snap, model_digest="sha256:m",
                permissions=("allow-files", "allow-shell"),
                remaining_steps=8, remaining_wall_seconds=120.0, rng_seed=7,
            )
            forked, branch_dir = fork_replay_state(state, root / "forkA", forced_action={"tool": "read_file"})
            self.assertEqual(forked.remaining_steps, 8)
            self.assertTrue((branch_dir / "solution.py").exists())

            os.symlink(ws / "solution.py", ws / "evil_link.py")
            with self.assertRaises(ValueError):
                capture_workspace_snapshot(ws)

    def test_metrics_stats_economics_and_holdout(self):
        empty_row = {"task": "t1", "repeat": 0, "evaluable": True, "operational_pass": False, "functional_pass": False, "agent": {"code": 0, "seconds": 3.0, "timeout": False}}
        empty_traj = {"messages": [{"role": "assistant", "content": ""}], "stats": {"toolCalls": 0}}
        self.assertEqual(classify_failure(empty_row, empty_traj), "empty_assistant_reply")

        base_rows = [{"task": f"t{i}", "repeat": r, "evaluable": True, "operational_pass": False, "functional_pass": False, "status": "task_failure", "agent": {"code": 0, "seconds": 10.0, "timeout": False}} for i in range(6) for r in range(2)]
        cand_rows = [{"task": f"t{i}", "repeat": r, "evaluable": True, "operational_pass": True, "functional_pass": True, "status": "pass", "agent": {"code": 0, "seconds": 5.0, "timeout": False}} for i in range(6) for r in range(2)]
        diffs = task_level_paired_differences(base_rows, cand_rows)
        self.assertEqual(len(diffs), 6)  # clustered by task, NOT 12 repeats!
        perm = paired_permutation_test(diffs)
        self.assertEqual(perm["mode"], "exact")
        self.assertAlmostEqual(perm["p_value_two_sided"], 2 / 64)
        ci = cluster_bootstrap_ci(diffs, seed=1)
        ni = noninferiority_check(ci, margin=0.02, preregistered_power_checked=False)
        self.assertTrue(ni["passes_numeric_bound"])
        self.assertFalse(ni["confirmatory_eligible"])

        reach = empirical_reach({"cfgA": base_rows, "cfgB": cand_rows})
        self.assertEqual(reach["empirical_reach_rate"], 1.0)
        curve = accuracy_cost_curve({"base": base_rows, "cand": cand_rows})
        self.assertEqual(curve[0]["arm"], "cand")

        be = break_even_episodes(10.0, 20.0, 5.0, baseline_episode_cost=1.0, adapted_episode_cost=0.5)
        self.assertTrue(be.amortizable)
        self.assertEqual(be.min_episodes_n, 71)  # strict > 35 / 0.5 = 70 -> 71
        self.assertAlmostEqual(cost_per_verified_success(100.0, 4), 25.0)
        self.assertAlmostEqual(expected_net_utility(0.8, 10.0, 1.5, 0.5), 6.0)

        hm = create_sealed_holdout_manifest(
            "hold-01", "MALA-01 v0.1.0", "sha256:b", "sha256:a", "E_vs_B", 0.02,
            [{"id": "h1", "family": "clamp", "seed": 901}],
        )
        d = hm.to_dict()
        self.assertTrue(verify_holdout_manifest(d))
        d["noninferiority_margin"] = 0.10
        self.assertFalse(verify_holdout_manifest(d))
        assert_split_disjointness({"t1"}, {"d1"}, {"h1"})
        with self.assertRaises(ValueError):
            assert_split_disjointness({"t1"}, {"t1"}, {"h1"})

    def test_loopback_decoding_proxy_fail_closed_and_telemetry(self):
        from evaluation.decoding_proxy import LoopbackDecodingProxy, summarize_telemetry_jsonl
        with tempfile.TemporaryDirectory() as td:
            telem = pathlib.Path(td) / "telem.jsonl"
            with self.assertRaises(ValueError):
                LoopbackDecodingProxy("https://example.com", {}, telem)
            with self.assertRaises(ValueError):
                LoopbackDecodingProxy("http://192.168.1.5:11434", {}, telem)
            telem.write_text(
                json.dumps({
                    "status": 200,
                    "elapsed_seconds": 0.5,
                    "usage": {"prompt_tokens": 100, "completion_tokens": 40, "total_tokens": 140, "prompt_tokens_details": {"cached_tokens": 50}},
                    "reasoning_chars": 120,
                    "content_chars": 30,
                    "tool_call_count": 1,
                }) + "\n",
                encoding="utf-8",
            )
            agg = summarize_telemetry_jsonl(telem)
            self.assertEqual(agg["calls"], 1)
            self.assertEqual(agg["prompt_tokens"], 100)
            self.assertEqual(agg["completion_tokens"], 40)
            self.assertEqual(agg["cached_tokens"], 50)
            self.assertEqual(agg["tool_calls"], 1)


if __name__ == "__main__":
    unittest.main()
