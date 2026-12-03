"""Tests for M0 source audit, BIBLIOGRAPHY.tsv parsing, and SHA-256 verification."""
import pathlib
import tempfile
import unittest

from evidence.ledger import (
    MODULE_SOURCES,
    build_evidence_ledger,
    load_bibliography_tsv,
    render_evidence_ledger_md,
    verify_sha256sums,
)

REPO_ROOT = pathlib.Path(__file__).resolve().parents[2]
HANDOFF_DIR = REPO_ROOT / "lab" / "evidence" / "handoff"


class EvidenceLedgerTests(unittest.TestCase):
    def test_bibliography_tsv_loads_all_81_entries(self):
        entries = load_bibliography_tsv(HANDOFF_DIR / "BIBLIOGRAPHY.tsv")
        self.assertEqual(len(entries), 81)
        by_id = {e.id: e for e in entries}
        self.assertEqual(by_id["R01"].verification_state, "VERIFIED_LOCAL_PDF")
        self.assertEqual(by_id["X01"].verification_state, "VERIFIED_LOCAL_REPO")
        self.assertEqual(by_id["X04"].verification_state, "VERIFIED_LOCAL_ARCHIVE")
        self.assertEqual(by_id["N01"].verification_state, "NOT_FETCHED")

    def test_frozen_mala01_sha256sums_pass(self):
        checks = verify_sha256sums(HANDOFF_DIR / "MALA-01-v0.1.0.SHA256SUMS", REPO_ROOT)
        self.assertEqual(len(checks), 7)
        for rel, info in checks.items():
            self.assertEqual(info["status"], "OK", f"hash check failed for {rel}: {info}")

    def test_build_ledger_and_epistemic_guards(self):
        checks = verify_sha256sums(HANDOFF_DIR / "MALA-01-v0.1.0.SHA256SUMS", REPO_ROOT)
        ledger = build_evidence_ledger(
            HANDOFF_DIR / "BIBLIOGRAPHY.tsv",
            repo_commit="78296a8",
            repo_tag="v0.10.0",
            mala01_checks=checks,
        )
        self.assertFalse(ledger["epistemic_guards"]["neon_internals_claimed"])
        self.assertTrue(ledger["epistemic_guards"]["author_figures_treated_as_unreproduced"])
        self.assertFalse(ledger["repository"]["nim_kernel_modified"])
        self.assertEqual(set(ledger["module_sources"].keys()), set(MODULE_SOURCES.keys()))
        md = render_evidence_ledger_md(ledger)
        self.assertIn("CLM-R01-01", md)
        self.assertIn("CLM-NEON-00", md)

    def test_malformed_or_duplicate_tsv_rejected(self):
        with tempfile.TemporaryDirectory() as td:
            p = pathlib.Path(td) / "bad.tsv"
            p.write_text(
                "id\ttitle\tyear\tlanding\tpdf\tstatus\tnote\n"
                "R01\tA\t2026\thttps://a\t\tok\t\n"
                "R01\tB\t2026\thttps://b\t\tok\t\n",
                encoding="utf-8",
            )
            with self.assertRaises(ValueError):
                load_bibliography_tsv(p)

            p.write_text("bad\theader\n", encoding="utf-8")
            with self.assertRaises(ValueError):
                load_bibliography_tsv(p)


if __name__ == "__main__":
    unittest.main()
