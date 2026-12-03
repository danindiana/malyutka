"""Tests for M7 WSP, M8 operators, M9 HyperThink, M10 destination choice, M11 registry."""
import math
import os
import pathlib
import tempfile
import unittest

from interventions.hyperthink.adapter import (
    DestinationCandidate,
    TaskScopedAdapterSession,
    TaskScopedDelta,
    select_destination_policy,
)
from interventions.operators.reference import (
    GatedOperatorHarness,
    detect_repeated_actions,
    validate_structured_tool_call,
    verify_bounded_arithmetic,
)
from interventions.wsp.proposal import (
    TensorEditProposal,
    apply_edit_to_disposable_copy,
    digest_tensor_store,
    make_norm_matched_random_control,
    make_sham_noop_control,
    rollback_edit,
)
from registry.store import (
    CandidateRegistry,
    assert_registry_disjoint_from_workspace,
    evaluate_promotion_gate,
    make_candidate_manifest,
)


class InterventionsAndRegistryTests(unittest.TestCase):
    def test_wsp_validation_disposable_copy_rollback_and_controls(self):
        base = {"layer0.mlp": {"shape": (2, 4), "dtype": "float32", "data": [0.1 * i for i in range(8)]}}
        base_digest = digest_tensor_store(base)

        prop = TensorEditProposal(
            proposal_id="wsp-001", tensor_id="layer0.mlp", shape=(2, 4), dtype="float32",
            operation="add", indices=(1, 5), values=(0.03, -0.04),
            max_l2_norm=0.06, max_linf_norm=0.05, expected_base_digest=base_digest,
            hypothesis="Adjust two sparse MLP entries within norm bound",
            proposer_id="teacher:offline",
        )
        edited, receipt = apply_edit_to_disposable_copy(base, prop)
        # Base store must remain untouched.
        self.assertEqual(digest_tensor_store(base), base_digest)
        self.assertNotEqual(receipt.post_digest, base_digest)
        self.assertAlmostEqual(receipt.delta_l2_norm, 0.05, places=6)

        # Bit-exact rollback.
        restored = rollback_edit(edited, receipt)
        self.assertEqual(digest_tensor_store(restored), base_digest)

        # Norm-matched random control and sham control.
        rnd_prop = make_norm_matched_random_control(base, receipt, seed=7)
        _, rnd_rcpt = apply_edit_to_disposable_copy(base, rnd_prop)
        self.assertAlmostEqual(rnd_rcpt.delta_l2_norm, receipt.delta_l2_norm, places=6)

        sham_prop = make_sham_noop_control(base, receipt)
        _, sham_rcpt = apply_edit_to_disposable_copy(base, sham_prop)
        self.assertEqual(sham_rcpt.post_digest, base_digest)

        # Reject invalid operation, NaN, norm overflow, wrong digest.
        for bad_kw in (
            {"operation": "exec"},
            {"values": (math.nan, 0.0)},
            {"max_l2_norm": 0.01},
            {"expected_base_digest": "wrong"},
            {"indices": (0, 99)},
        ):
            kw = prop.__dict__.copy()
            kw.update(bad_kw)
            with self.assertRaises(ValueError):
                apply_edit_to_disposable_copy(base, TensorEditProposal(**kw))

    def test_m8_reference_operators_and_ablation_modes(self):
        rep = detect_repeated_actions(
            [{"tool": "read_file", "args": {"path": "a.py"}}] * 3, window=3, threshold=3
        )
        self.assertTrue(rep["repeated"])

        ok = validate_structured_tool_call({"name": "read_file", "args": {"path": "a.py"}}, {"read_file": {"path"}})
        self.assertTrue(ok["valid"])
        bad = validate_structured_tool_call({"name": "exec_host", "args": {}}, {"read_file": {"path"}})
        self.assertFalse(bad["valid"])

        arith = verify_bounded_arithmetic("(3 * 7) + 4 - 2", 23)
        self.assertTrue(arith["matches"])
        with self.assertRaises(ValueError):
            verify_bounded_arithmetic("__import__('os').system('id')", 0)
        with self.assertRaises(ValueError):
            verify_bounded_arithmetic("10 ** 100", 0)

        harness = GatedOperatorHarness("arith", verify_bounded_arithmetic)
        self.assertTrue(harness.run("active", "2+2", 4).result["matches"])
        self.assertIsNone(harness.run("gate_off", "2+2", 4).result)
        self.assertEqual(harness.run("sham", "2+2", 4).result, {"sham": True})
        self.assertIsNone(harness.run("no_operator", "2+2", 4).result)

    def test_m9_hyperthink_immutable_base_and_m10_destination_selector(self):
        sess = TaskScopedAdapterSession({"w": [1.0, 2.0, 3.0]})
        delta = TaskScopedDelta("clamp-101", "hyperthink", {"w": (0.1, 0.0, -0.1)}, 0.012, 24)
        w_active = sess.begin_task(delta)
        self.assertAlmostEqual(w_active["w"][0], 1.1)
        with self.assertRaises(RuntimeError):
            sess.begin_task(delta)  # must reset before next task
        restored_digest = sess.end_task()
        self.assertEqual(restored_digest, sess.base_digest)

        decision = select_destination_policy(
            [
                DestinationCandidate("persistent_weights", "c_unsafe", 0.99, 0.0, 0.1, 0.0, False),
                DestinationCandidate("task_adapter", "c_forget", 0.95, 0.05, 0.2, 0.1, True),
                DestinationCandidate("executable_code", "c_code", 0.85, 0.0, 0.05, 0.02, True),
                DestinationCandidate("context", "c_ctx", 0.70, 0.0, 0.30, 0.0, True),
            ],
            value_per_success=10.0,
            max_retention_drop=0.02,
        )
        self.assertEqual(decision["selected"]["candidate_id"], "c_code")
        self.assertEqual(len(decision["rejected"]), 2)

    def test_m11_registry_containment_and_operator_only_promotion(self):
        with tempfile.TemporaryDirectory() as td:
            root = pathlib.Path(td)
            ws = root / "workspace"
            ws.mkdir()
            with self.assertRaises(ValueError):
                assert_registry_disjoint_from_workspace(ws / "reg", ws)

            reg_dir = root / "registry"
            reg = CandidateRegistry(reg_dir, workspace_dir=ws)
            m_dev = make_candidate_manifest(
                "cand-dev-1", "E", "MALA-01 v0.1.0", "78296a8",
                "sha256:base", "sha256:cand", "sha256:base",
                evaluation_split="dev", holdout_manifest_sha256=None,
                metrics={"op_rate": 0.9}, security_suite_passed=True,
                invariant_violations=0, rollback_tested=True,
            )
            reg.register(m_dev)
            with self.assertRaises(FileExistsError):
                reg.register(m_dev)  # immutable

            # Dev split cannot promote.
            d_dev = evaluate_promotion_gate(m_dev, "operator:dan", True, True)
            self.assertFalse(d_dev.approved)

            # Sealed holdout with operator approval passes; model identity fails.
            m_hold = make_candidate_manifest(
                "cand-hold-1", "E", "MALA-01 v0.1.0", "78296a8",
                "sha256:base", "sha256:cand", "sha256:base",
                evaluation_split="holdout_sealed", holdout_manifest_sha256="sha256:holdout",
                metrics={"op_rate": 0.9}, security_suite_passed=True,
                invariant_violations=0, rollback_tested=True,
            )
            self.assertFalse(evaluate_promotion_gate(m_hold, "model:qwen", True, True).approved)
            self.assertTrue(evaluate_promotion_gate(m_hold, "operator:dan", True, True).approved)


if __name__ == "__main__":
    unittest.main()
