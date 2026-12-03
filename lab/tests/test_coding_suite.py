"""Unit and bubblewrap oracle self-tests for the MALA-02 independent coding suite."""
import pathlib
import tempfile
import unittest

from evaluation.coding_runner import verify_workspace_bwrap
from evaluation.coding_suite import FAMILIES, build_split
from evaluation.holdout import (
    assert_split_disjointness,
    create_sealed_holdout_manifest,
    verify_holdout_manifest,
)


class CodingSuiteTests(unittest.TestCase):
    def test_splits_are_disjoint_and_have_expected_sizes(self):
        tr = build_split("train")
        dv = build_split("dev")
        ho = build_split("sealed_holdout")
        self.assertEqual(len(tr), 18)
        self.assertEqual(len(dv), 12)
        self.assertEqual(len(ho), 18)
        assert_split_disjointness(
            {t.task_id for t in tr},
            {t.task_id for t in dv},
            {t.task_id for t in ho},
        )
        self.assertEqual({t.family for t in dv}, set(FAMILIES))

    def test_buggy_fixtures_fail_and_reference_solutions_pass_in_bwrap(self):
        # Verify one task from every single family inside real read-only bwrap
        dev = build_split("dev")
        seen = set()
        for task in dev:
            if task.family in seen:
                continue
            seen.add(task.family)
            with tempfile.TemporaryDirectory() as td:
                ws = pathlib.Path(td)
                # Buggy starter must fail oracle
                for rel, txt in task.buggy_files.items():
                    (ws / rel).write_text(txt, encoding="utf-8")
                v_bug = verify_workspace_bwrap(ws, task)
                self.assertFalse(v_bug["functional_pass"], f"{task.task_id} buggy starter unexpectedly passed")

                # Reference solution must pass 30/30 inside bwrap
                for rel, txt in task.reference_files.items():
                    (ws / rel).write_text(txt, encoding="utf-8")
                v_ref = verify_workspace_bwrap(ws, task)
                self.assertTrue(v_ref["functional_pass"], f"{task.task_id} reference failed: {v_ref}")
                self.assertEqual(v_ref["passed"], 30)
                self.assertEqual(v_ref["total"], 30)

    def test_sealed_holdout_manifest_roundtrip(self):
        ho = build_split("sealed_holdout")
        manifest = create_sealed_holdout_manifest(
            manifest_id="mala02-sealed-holdout-v1",
            protocol_version="MALA-02-additive-v0.1",
            baseline_config_sha256="sha256:baseline",
            analysis_script_sha256="sha256:plan",
            primary_contrast="Arm_B_or_I_vs_Arm_A",
            noninferiority_margin=0.05,
            tasks=[t.public_manifest_entry() for t in ho],
        )
        self.assertTrue(verify_holdout_manifest(manifest.to_dict()))


if __name__ == "__main__":
    unittest.main()
