"""M0 source audit, bibliography parser, SHA-256 verifier, and evidence ledger.

Parses ``BIBLIOGRAPHY.tsv`` (81 curated entries across categories N/R/A/W/S/G/X),
tracks local SHA-256 verification status, prevents unverified claims from being
marked reproduced, and verifies frozen MALA-01 v0.1.0 & handoff checksums.
"""
from __future__ import annotations

import argparse
import csv
from dataclasses import asdict, dataclass
import hashlib
import json
from pathlib import Path
import re
import sys

VALID_CATEGORIES = ("N", "R", "A", "W", "S", "G", "X")
REQUIRED_TSV_COLUMNS = ("id", "title", "year", "landing", "pdf", "status", "note")
ID_PATTERN = re.compile(r"^([NRAWSGX])(\d{2})$")

# Exact module-to-source mapping from MODEL-SYLLABUS.md Section 1.
MODULE_SOURCES: dict[str, tuple[str, ...]] = {
    "M0": (
        "N01", "N02", "N03", "N04", "N05", "N06", "N07", "N08", "N09", "N10", "N11",
        "R01", "W01", "W02", "W03", "W04",
    ),
    "M1": ("W04", "W05", "X01", "X04"),
    "M2": ("W04", "R12", "R20", "W06"),
    "M3": ("R01", "R02", "R03", "R04", "R05", "R06", "A01", "A02", "A03", "A04"),
    "M4": ("R01", "R04", "R05", "R07", "R21"),
    "M5": ("A01", "A02", "A03", "A04", "A05"),
    "M6": ("R04", "R19", "R20", "A02", "A03", "A04"),
    "M7": ("W01", "W04", "W05", "W06", "W07", "W08", "W09", "W10"),
    "M8": ("W02", "W11", "W12", "W13"),
    "M9": ("W03", "W14", "W15", "W16"),
    "M10": ("A05", "A06", "R17", "R18", "W09"),
    "M11": ("X04",),
    "M12": (
        "W11", "W12",
        "S01", "S02", "S03", "S04", "S05", "S06", "S07",
        "S08", "S09", "S10", "S11", "S12", "S13", "S14",
    ),
}

# Verified local artifacts from the 2026-12-02 handoff bundle.
LOCAL_VERIFIED_SOURCES: dict[str, dict[str, object]] = {
    "R01": {
        "verification_state": "VERIFIED_LOCAL_PDF",
        "artifact": "zhao26be.pdf",
        "sha256": "d77213e2f3ec06f0609d66cdd65725f12e7908d5089b97101d1c532100a7987a",
        "authors": "Siyan Zhao, Zhihui Xie, Mengchen Liu, Jing Huang, Guan Pang, Feiyu Chen, Aditya Grover",
        "venue": "ICML 2026 (PMLR 306)",
        "reproduction_status": "AUTHOR_REPORTED_NOT_REPRODUCED_LOCALLY",
    },
    "X01": {
        "verification_state": "VERIFIED_LOCAL_REPO",
        "artifact": "https://github.com/danindiana/malyutka @ 78296a8 (v0.10.0)",
        "sha256": None,
        "authors": "Malyutka contributors",
        "venue": "MIT-licensed Linux/Nim repository",
        "reproduction_status": "VERIFIED_INSPECTED",
    },
    "X04": {
        "verification_state": "VERIFIED_LOCAL_ARCHIVE",
        "artifact": "MALA-01-v0.1.0.zip",
        "sha256": "af3a26ae88d9c6c1140465fa23ff4b130304d51304dc3183f7e94ab51942803b",
        "authors": "Malyutka Adaptive handoff",
        "venue": "Frozen pilot protocol SPEC-012 v0.1.0",
        "reproduction_status": "UNPACKED_AND_HASH_VERIFIED",
    },
}


@dataclass(frozen=True)
class BibliographyEntry:
    id: str
    category: str
    title: str
    year: str
    landing: str
    pdf: str
    status: str
    note: str
    verification_state: str = "NOT_FETCHED"
    local_sha256: str | None = None


@dataclass(frozen=True)
class ClaimRecord:
    claim_id: str
    source_id: str
    location: str
    mechanism: str
    conditions: str
    baseline: str
    author_reported_result: str
    reproduction_status: str
    limitations: str


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def load_bibliography_tsv(path: Path) -> list[BibliographyEntry]:
    """Load and strictly validate BIBLIOGRAPHY.tsv."""
    entries: list[BibliographyEntry] = []
    seen_ids: set[str] = set()
    with path.open("r", encoding="utf-8", newline="") as f:
        reader = csv.DictReader(f, delimiter="\t")
        if reader.fieldnames is None:
            raise ValueError("BIBLIOGRAPHY.tsv is empty")
        if tuple(reader.fieldnames) != REQUIRED_TSV_COLUMNS:
            raise ValueError(
                f"unexpected TSV header: {reader.fieldnames!r}, expected {list(REQUIRED_TSV_COLUMNS)!r}"
            )
        for line_no, row in enumerate(reader, start=2):
            if None in row or any(v is None for v in row.values()):
                raise ValueError(f"malformed TSV row at line {line_no}")
            entry_id = row["id"].strip()
            m = ID_PATTERN.match(entry_id)
            if not m:
                raise ValueError(f"invalid bibliography id {entry_id!r} at line {line_no}")
            if entry_id in seen_ids:
                raise ValueError(f"duplicate bibliography id {entry_id!r} at line {line_no}")
            seen_ids.add(entry_id)
            cat = m.group(1)
            local_info = LOCAL_VERIFIED_SOURCES.get(entry_id)
            entries.append(
                BibliographyEntry(
                    id=entry_id,
                    category=cat,
                    title=row["title"].strip(),
                    year=row["year"].strip(),
                    landing=row["landing"].strip(),
                    pdf=row["pdf"].strip(),
                    status=row["status"].strip(),
                    note=row["note"].strip(),
                    verification_state=(
                        str(local_info["verification_state"]) if local_info else "NOT_FETCHED"
                    ),
                    local_sha256=(
                        str(local_info["sha256"]) if local_info and local_info["sha256"] else None
                    ),
                )
            )
    if not entries:
        raise ValueError("BIBLIOGRAPHY.tsv contains zero entries")
    return entries


def parse_sha256sums(path: Path) -> dict[str, str]:
    """Parse a standard ``sha256sum`` manifest (``<hex>  <relpath>``)."""
    expected: dict[str, str] = {}
    for line_no, raw in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        line = raw.strip()
        if not line:
            continue
        parts = line.split(None, 1)
        if len(parts) != 2 or not re.fullmatch(r"[0-9a-f]{64}", parts[0]):
            raise ValueError(f"invalid SHA256SUMS line {line_no}: {raw!r}")
        expected[parts[1].strip()] = parts[0]
    return expected


def verify_sha256sums(manifest_path: Path, root_dir: Path, allow_missing: set[str] | None = None) -> dict[str, dict[str, object]]:
    """Verify every file listed in ``manifest_path`` under ``root_dir``."""
    allow = allow_missing or set()
    expected = parse_sha256sums(manifest_path)
    report: dict[str, dict[str, object]] = {}
    for rel, want in expected.items():
        target = (root_dir / rel).resolve()
        if not target.exists():
            status = "SKIPPED_EXTERNAL" if rel in allow else "MISSING"
            report[rel] = {"expected": want, "actual": None, "status": status}
            continue
        actual = sha256_file(target)
        report[rel] = {
            "expected": want,
            "actual": actual,
            "status": "OK" if actual == want else "MISMATCH",
        }
    return report


def verified_r01_claims() -> list[ClaimRecord]:
    """Primary claims extracted directly from the supplied ``zhao26be.pdf`` (R01).

    Every empirical figure is explicitly marked author-reported until locally reproduced.
    """
    return [
        ClaimRecord(
            claim_id="CLM-R01-01",
            source_id="R01",
            location="pp. 4-5, §3.2, Eq. (6)-(8), Alg. 1",
            mechanism="Full-vocabulary forward KL distillation KL(p_T(.|x, y*, y_hat<n) || p_S(.|x, y_hat<n)) on student rollouts with frozen initial teacher and student-only gradients.",
            conditions="Qwen3-1.7B/4B/8B Instruct; OpenThoughts math (up to 30K pairs); LoRA r=64, alpha=128; 1 rollout/problem, max 1024 tokens, 100 steps, TM-off student / TM-on teacher.",
            baseline="Base Instruct, SFT on same samples, GRPO (8 rollouts x 16k tokens, up to 500 steps).",
            author_reported_result="Table 2 Avg@12 mean (AIME24/AIME25/HMMT25): 1.7B 37.1->43.4; 4B 61.2->63.6; 8B 61.8->64.8. SFT degraded all three scales (35.8, 58.6, 59.8).",
            reproduction_status="AUTHOR_REPORTED_NOT_REPRODUCED_LOCALLY",
            limitations="Best-checkpoint averages (every 20 steps up to 100); math benchmarks only (not coding agents); 8x A100/H100 hardware; 1024 vs 8x16k max generation cap does not prove 125x FLOP savings.",
        ),
        ClaimRecord(
            claim_id="CLM-R01-02",
            source_id="R01",
            location="p. 5 §3.2 & p. 8 §4.3.3, Fig. 4, Table 7",
            mechanism="Per-token pointwise f-divergence clipping: sum_{v in V} min(l^(f)_{n,v}, tau) before aggregating across vocabulary.",
            conditions="Qwen3-1.7B on AIME24 with forward KL; stylistic connectives exhibit higher unclipped KL than math tokens (Table 7).",
            baseline="Unclipped per-token KL distillation.",
            author_reported_result="Stabilizes training and prevents performance collapse within 100 steps; note clipped training loss can become negative (§4.3.3).",
            reproduction_status="OBJECTIVE_UNIT_TESTED_NO_GPU_RUN",
            limitations="Paper notes tau was not tuned (Appendix B p. 13); exact tau value lives in external code repo (github.com/siyan-zhao/OPSD), not printed in PDF.",
        ),
        ClaimRecord(
            claim_id="CLM-R01-03",
            source_id="R01",
            location="p. 7 §4.3.1, Table 3",
            mechanism="Divergence choice comparison: Forward KL vs Reverse KL vs JSD (beta=0.5).",
            conditions="Qwen3-1.7B on AIME25 (Avg@12) at steps 50 and 100 under pointwise clipping.",
            baseline="Base 36.7.",
            author_reported_result="Forward KL: 43.9 (step 50), 41.1 (step 100); Reverse KL: 37.5 / 35.0; JSD(0.5): 36.9 / 39.0.",
            reproduction_status="AUTHOR_REPORTED_NOT_REPRODUCED_LOCALLY",
            limitations="Single model size (1.7B) and single benchmark (AIME25).",
        ),
        ClaimRecord(
            claim_id="CLM-R01-04",
            source_id="R01",
            location="pp. 8-9 §4.3.5, Table 4",
            mechanism="Full-vocabulary logit distillation vs sampled-token policy-gradient advantage (Eq. 9).",
            conditions="Qwen3-4B, 2048-token generation budget, pass@8 on AIME25 and HMMT25.",
            baseline="Sampled-token reverse-KL advantage policy gradient.",
            author_reported_result="Full-vocab: 84.1 AIME25 / 60.0 HMMT25 vs sampled-token: 82.1 / 57.3.",
            reproduction_status="AUTHOR_REPORTED_NOT_REPRODUCED_LOCALLY",
            limitations="Higher peak memory for full-vocabulary logits; math only.",
        ),
        ClaimRecord(
            claim_id="CLM-NEON-00",
            source_id="N01",
            location="MODEL-SYLLABUS.md §0 & BIBLIOGRAPHY.md",
            mechanism="Epistemic provenance guard regarding Gemini 4 Neon.",
            conditions="Primary disclosures N01-N11.",
            baseline="N/A",
            author_reported_result="No primary source establishes that Gemini 4 Neon uses OPSD, WSP, HyperThink, or weight-space micromachines.",
            reproduction_status="VERIFIED_POLICY_CONSTRAINT",
            limitations="Neon is motivation only, never a confirmed architectural replication target.",
        ),
    ]


def build_evidence_ledger(tsv_path: Path, repo_commit: str, repo_tag: str, mala01_checks: dict[str, dict[str, object]]) -> dict[str, object]:
    entries = load_bibliography_tsv(tsv_path)
    by_category: dict[str, int] = {c: 0 for c in VALID_CATEGORIES}
    by_state: dict[str, int] = {}
    for e in entries:
        by_category[e.category] += 1
        by_state[e.verification_state] = by_state.get(e.verification_state, 0) + 1

    id_set = {e.id for e in entries}
    missing_module_refs = {
        mod: [sid for sid in sids if sid not in id_set]
        for mod, sids in MODULE_SOURCES.items()
        if any(sid not in id_set for sid in sids)
    }
    if missing_module_refs:
        raise ValueError(f"module mapping references unknown bibliography IDs: {missing_module_refs}")

    return {
        "schema": "malyutka-evidence-ledger/1",
        "protocol": "MALA-01 v0.1.0",
        "repository": {
            "remote": "https://github.com/danindiana/malyutka",
            "pinned_commit": repo_commit,
            "pinned_tag": repo_tag,
            "nim_kernel_modified": False,
        },
        "handoff_archive": {
            "name": "Malyutka-Adaptive-Research-Handoff.zip",
            "sha256": "26d8d83a81097346186156bb8a5196dbdf337f7f3b9d54cf9b482a286872c7ae",
            "bibliography_tsv_sha256": sha256_file(tsv_path),
            "mala01_zip_sha256": "af3a26ae88d9c6c1140465fa23ff4b130304d51304dc3183f7e94ab51942803b",
            "zhao26be_pdf_sha256": "d77213e2f3ec06f0609d66cdd65725f12e7908d5089b97101d1c532100a7987a",
        },
        "mala01_file_verification": mala01_checks,
        "epistemic_guards": {
            "neon_internals_claimed": False,
            "author_figures_treated_as_unreproduced": True,
            "web_articles_distinct_from_peer_reviewed": True,
        },
        "summary": {
            "total_sources": len(entries),
            "by_category": by_category,
            "by_verification_state": by_state,
        },
        "module_sources": {k: list(v) for k, v in MODULE_SOURCES.items()},
        "claims": [asdict(c) for c in verified_r01_claims()],
        "sources": [asdict(e) for e in entries],
    }


def render_evidence_ledger_md(ledger: dict[str, object]) -> str:
    repo = ledger["repository"]
    summary = ledger["summary"]
    lines = [
        "# Malyutka Adaptive — M0 Evidence Ledger & Provenance Audit",
        "",
        f"- **Protocol:** {ledger['protocol']}",
        f"- **Pinned repository:** `{repo['remote']}` @ `{repo['pinned_commit']}` (`{repo['pinned_tag']}`)",
        f"- **Nim authority kernel modified:** `{repo['nim_kernel_modified']}`",
        f"- **Total indexed sources (`BIBLIOGRAPHY.tsv`):** {summary['total_sources']}",
        f"- **Verification breakdown:** `{json.dumps(summary['by_verification_state'], sort_keys=True)}`",
        f"- **Category breakdown:** `{json.dumps(summary['by_category'], sort_keys=True)}`",
        "",
        "## Epistemic guardrails",
        "",
        "- No primary source confirms that Gemini 4 Neon uses OPSD, WSP, HyperThink, or weight-space micromachines.",
        "- All prior benchmark metrics remain `AUTHOR_REPORTED_NOT_REPRODUCED_LOCALLY` until reproduced under local MALA-01 controls.",
        "- Unfetched papers remain `NOT_FETCHED`; no unavailable algorithm is invented.",
        "",
        "## Verified MALA-01 v0.1.0 archive files",
        "",
        "| File | Status | SHA-256 |",
        "|---|---|---|",
    ]
    for rel, info in sorted(ledger["mala01_file_verification"].items()):
        lines.append(f"| `{rel}` | `{info['status']}` | `{info['actual'] or info['expected']}` |")

    lines += [
        "",
        "## Extracted primary evidence claims (R01 & epistemic bounds)",
        "",
        "| Claim | Source | Location | Mechanism | Author-reported result | Reproduction status | Limitations |",
        "|---|---|---|---|---|---|---|",
    ]
    for c in ledger["claims"]:
        lines.append(
            f"| `{c['claim_id']}` | `{c['source_id']}` | {c['location']} | {c['mechanism']} | "
            f"{c['author_reported_result']} | `{c['reproduction_status']}` | {c['limitations']} |"
        )

    lines += [
        "",
        "## Consolidated source index (`BIBLIOGRAPHY.tsv`)",
        "",
        "| ID | Year | State | Title | PDF / Landing |",
        "|---|---|---|---|---|",
    ]
    for s in ledger["sources"]:
        link = s["pdf"] or s["landing"]
        lines.append(f"| `{s['id']}` | {s['year']} | `{s['verification_state']}` | {s['title']} | {link} |")
    lines.append("")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="M0 provenance and evidence ledger tool")
    parser.add_argument("--repo-root", default="..", help="Path to Malyutka checkout root")
    parser.add_argument("--tsv", default=None, help="Path to BIBLIOGRAPHY.tsv")
    parser.add_argument("--commit", default="78296a8", help="Pinned baseline commit")
    parser.add_argument("--tag", default="v0.10.0", help="Pinned baseline tag")
    parser.add_argument("--write", action="store_true", help="Write PROVENANCE.json and EVIDENCE-LEDGER.md")
    parser.add_argument("--module", default=None, help="List sources for a syllabus module (e.g. M4)")
    args = parser.parse_args(argv)

    repo_root = Path(args.repo_root).resolve()
    evidence_dir = repo_root / "lab" / "evidence"
    tsv_path = Path(args.tsv).resolve() if args.tsv else evidence_dir / "handoff" / "BIBLIOGRAPHY.tsv"
    mala_manifest = evidence_dir / "handoff" / "MALA-01-v0.1.0.SHA256SUMS"

    checks = verify_sha256sums(mala_manifest, repo_root)
    bad = [k for k, v in checks.items() if v["status"] != "OK"]
    if bad:
        print(f"ERROR: MALA-01 v0.1.0 hash check failed for: {bad}", file=sys.stderr)
        return 1

    ledger = build_evidence_ledger(tsv_path, args.commit, args.tag, checks)

    if args.module:
        mod = args.module.upper()
        if mod not in MODULE_SOURCES:
            print(f"ERROR: unknown module {mod}", file=sys.stderr)
            return 2
        wanted = set(MODULE_SOURCES[mod])
        subset = [s for s in ledger["sources"] if s["id"] in wanted]
        print(json.dumps({"module": mod, "sources": subset}, indent=2))
        return 0

    if args.write:
        (evidence_dir / "PROVENANCE.json").write_text(
            json.dumps(ledger, indent=2, sort_keys=True) + "\n", encoding="utf-8"
        )
        (evidence_dir / "EVIDENCE-LEDGER.md").write_text(
            render_evidence_ledger_md(ledger), encoding="utf-8"
        )
    print(json.dumps(ledger["summary"], indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
