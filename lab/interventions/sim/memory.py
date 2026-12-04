"""Self-Improvement Memory (SIM) data model, update operator, and prompt views.

Faithfully implements Section 3.2, Section 3.3, and Appendix D (D.1–D.3) of
Yu et al. (2026), "Self-Improvement Memory Enables Continual Recursive
Self-Improvement" (arXiv:2611.18856v2).

Key invariants (SPEC-014 S3, S4):
- Eq. (2): Each entry is m_i = (c_i, [(a_ij, o_ij, p_ij)]_j).
- Eq. (3): U(M_t, empty) = M_t; only selected edits are recorded, retaining
  their full predicted/fixed/missed outcomes even when predictions fail or
  later edits replace the mechanism.
- Appendix D.1: Entries with identical normalized root-cause text merge
  deterministically without dropping attempts, recording merged IDs in aliases.
- Section 3.2: Both proposer and selector read the complete SIM (under the
  active memory condition) without retrieval or truncation.
- Security: On-disk SIM files refuse symlinks and workspace overlap.
"""
from __future__ import annotations

from copy import deepcopy
from dataclasses import asdict, dataclass, field
import hashlib
import json
import os
from pathlib import Path
import re
from typing import Any

SIM_SCHEMA = "malyutka-sim/1"

MEMORY_CONDITIONS: tuple[str, ...] = (
    "cold_start",
    "harness_transfer",
    "problem_only",
    "full_sim",
)

# Appendix D.2: Eight prompt guidance rules for Proposer and Selector.
APPENDIX_D2_GUIDANCE: tuple[str, ...] = (
    "1. Treat entries as prior experience, with flexibility to choose a different edit.",
    "2. Check the domain, benchmark, and model behind each entry.",
    "3. Start with an existing diagnosis when it explains the current failure.",
    "4. Reuse the rationale and reassess the edit after a benchmark or model change.",
    "5. Revise, replace, or override a harness modification when new evidence warrants it.",
    "6. Revisit a tested direction only when new evidence justifies it.",
    "7. Create a new problem entry when existing diagnoses do not explain the failure.",
    "8. Give task-specific evidence more weight in similar settings and less when both benchmark and model change.",
)


def normalize_root_cause(text: str) -> str:
    """Deterministic normalization for identical root-cause merging (Appendix D.1)."""
    cleaned = re.sub(r"\s+", " ", str(text or "").strip().lower())
    return cleaned.strip(" .;:!?")


def _assert_path_safe(path: Path, workspace_dir: Path | None = None) -> None:
    if path.is_symlink():
        raise ValueError(f"SIM path must not be a symlink: {path}")
    for parent in path.parents:
        if parent.is_symlink():
            raise ValueError(f"SIM parent path must not be a symlink: {parent}")
    if workspace_dir is not None:
        ws = workspace_dir.resolve()
        target = path.resolve()
        if target == ws or ws in target.parents or target in ws.parents:
            raise ValueError(
                f"authority boundary violation: SIM path {target} overlaps agent workspace {ws}"
            )


@dataclass
class SIMAttempt:
    """Single selected edit attempt (a_ij, o_ij, p_ij) stored inside a SIM problem entry."""

    round: int
    sample: str
    accepted: bool
    backfilled: bool
    what: str
    files: str
    predicted: list[str]
    fixed: list[str]
    missed: list[str]
    passed: int
    total: int
    domain: str
    rationale: str = ""
    regressed: list[str] = field(default_factory=list)
    score: float = 0.0
    benchmark: str = ""
    policy: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "round": int(self.round),
            "sample": str(self.sample),
            "accepted": bool(self.accepted),
            "backfilled": bool(self.backfilled),
            "what": str(self.what),
            "rationale": str(self.rationale),
            "files": str(self.files),
            "predicted": [str(x) for x in self.predicted],
            "fixed": [str(x) for x in self.fixed],
            "missed": [str(x) for x in self.missed],
            "regressed": [str(x) for x in self.regressed],
            "passed": int(self.passed),
            "total": int(self.total),
            "score": round(float(self.score), 4),
            "domain": str(self.domain),
            "benchmark": str(self.benchmark or self.domain),
            "policy": str(self.policy),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "SIMAttempt":
        total = int(data.get("total", 0))
        passed = int(data.get("passed", 0))
        default_score = (100.0 * passed / total) if total > 0 else 0.0
        return cls(
            round=int(data["round"]),
            sample=str(data.get("sample", "s1")),
            accepted=bool(data.get("accepted", True)),
            backfilled=bool(data.get("backfilled", False)),
            what=str(data.get("what", "")),
            rationale=str(data.get("rationale", "")),
            files=str(data.get("files", "")),
            predicted=[str(x) for x in (data.get("predicted") or [])],
            fixed=[str(x) for x in (data.get("fixed") or [])],
            missed=[str(x) for x in (data.get("missed") or [])],
            regressed=[str(x) for x in (data.get("regressed") or [])],
            passed=passed,
            total=total,
            score=float(data.get("score", default_score)),
            domain=str(data.get("domain", "")),
            benchmark=str(data.get("benchmark", data.get("domain", ""))),
            policy=str(data.get("policy", "")),
        )


@dataclass
class SIMProblem:
    """One recurring harness problem entry m_i = (c_i, [(a_ij, o_ij, p_ij)]_j)."""

    id: str
    name: str
    opened_round: int
    attempts: list[SIMAttempt] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "opened_round": int(self.opened_round),
            "attempts": [a.to_dict() for a in self.attempts],
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "SIMProblem":
        return cls(
            id=str(data["id"]),
            name=str(data["name"]),
            opened_round=int(data["opened_round"]),
            attempts=[SIMAttempt.from_dict(a) for a in (data.get("attempts") or [])],
        )


class SelfImprovementMemory:
    """Structured Self-Improvement Memory M_t stored in a single JSON file."""

    def __init__(
        self,
        next_id: int = 1,
        carried_from: dict[str, Any] | None = None,
        aliases: dict[str, str] | None = None,
        problems: list[SIMProblem] | None = None,
    ) -> None:
        self.next_id = max(1, int(next_id))
        self.carried_from: dict[str, Any] | None = deepcopy(carried_from) if carried_from is not None else None
        self.aliases: dict[str, str] = dict(aliases or {})
        self.problems: list[SIMProblem] = list(problems or [])
        self.merge_identical_problems()

    @classmethod
    def create_empty(cls) -> "SelfImprovementMemory":
        return cls(next_id=1, carried_from=None, aliases={}, problems=[])

    def clone(self) -> "SelfImprovementMemory":
        return SelfImprovementMemory.from_dict(self.to_dict())

    def resolve_problem_id(self, problem_id: str | None) -> str | None:
        """Follow alias mappings transitively with cycle protection."""
        if not problem_id:
            return None
        cur = str(problem_id).strip()
        seen: set[str] = set()
        while cur in self.aliases and cur not in seen:
            seen.add(cur)
            cur = self.aliases[cur]
        return cur

    def get_problem(self, problem_id: str | None) -> SIMProblem | None:
        resolved = self.resolve_problem_id(problem_id)
        if not resolved:
            return None
        for prob in self.problems:
            if prob.id == resolved:
                return prob
        return None

    def find_by_root_cause(self, root_cause: str) -> SIMProblem | None:
        norm = normalize_root_cause(root_cause)
        if not norm:
            return None
        for prob in self.problems:
            if normalize_root_cause(prob.name) == norm:
                return prob
        return None

    def merge_identical_problems(self) -> list[tuple[str, str]]:
        """Merge entries with identical normalized root-cause text without losing attempts."""
        by_norm: dict[str, SIMProblem] = {}
        merged_pairs: list[tuple[str, str]] = []
        retained: list[SIMProblem] = []
        for prob in self.problems:
            norm = normalize_root_cause(prob.name)
            if norm and norm in by_norm:
                canonical = by_norm[norm]
                canonical.attempts.extend(prob.attempts)
                canonical.opened_round = min(canonical.opened_round, prob.opened_round)
                self.aliases[prob.id] = canonical.id
                # Re-point any existing aliases targeting prob.id.
                for k, v in list(self.aliases.items()):
                    if v == prob.id:
                        self.aliases[k] = canonical.id
                merged_pairs.append((prob.id, canonical.id))
            else:
                if norm:
                    by_norm[norm] = prob
                retained.append(prob)
        self.problems = retained
        return merged_pairs

    def update(
        self,
        selected_event: dict[str, Any] | None,
    ) -> "SelfImprovementMemory":
        """Pure update operator M_{t+1} = U(M_t, e_t) (Section 3.2).

        If selected_event is None (no candidate accepted), returns an equal copy
        with zero changes (U(M_t, empty) = M_t).
        """
        updated = self.clone()
        if selected_event is None:
            return updated

        problem_id = selected_event.get("problem_id")
        root_cause = str(selected_event.get("root_cause") or "").strip()
        if not root_cause and not problem_id:
            raise ValueError("selected_event must provide problem_id or root_cause")

        attempt_raw = selected_event.get("attempt")
        if isinstance(attempt_raw, SIMAttempt):
            attempt = deepcopy(attempt_raw)
        elif isinstance(attempt_raw, dict):
            attempt = SIMAttempt.from_dict(attempt_raw)
        else:
            raise ValueError("selected_event must include an 'attempt' dict or SIMAttempt")

        target = updated.get_problem(problem_id) if problem_id else None
        if target is None and root_cause:
            target = updated.find_by_root_cause(root_cause)

        if target is not None:
            target.attempts.append(attempt)
            # If the caller supplied a distinct root_cause that matches another entry,
            # merge deterministically; otherwise preserve canonical problem name.
        else:
            new_id = f"P{updated.next_id}"
            updated.next_id += 1
            if not root_cause:
                root_cause = f"unspecified harness issue ({new_id})"
            updated.problems.append(
                SIMProblem(
                    id=new_id,
                    name=root_cause,
                    opened_round=int(attempt.round),
                    attempts=[attempt],
                )
            )

        updated.merge_identical_problems()
        return updated

    def carry_forward(
        self,
        source_arm: str,
        source_domain: str,
        into_arm: str,
        source_benchmark: str = "",
        source_policy: str = "",
    ) -> "SelfImprovementMemory":
        """Carry source SIM M_S into target CRSI with provenance (Appendix D.3)."""
        copied = self.clone()
        copied.carried_from = {
            "arm": str(source_arm),
            "domain": str(source_domain),
            "benchmark": str(source_benchmark or source_domain),
            "policy": str(source_policy),
            "into": str(into_arm),
        }
        return copied

    def project_view(self, condition: str) -> dict[str, Any] | None:
        """Project SIM under one of the four experimental conditions (Figure 6, §3.3).

        - cold_start / harness_transfer: None (no SIM visible)
        - problem_only: root causes only (id, name, opened_round; no edits, outcomes, or provenance)
        - full_sim: full complete record without retrieval or truncation
        """
        if condition not in MEMORY_CONDITIONS:
            raise ValueError(f"unknown memory condition: {condition!r}")
        if condition in ("cold_start", "harness_transfer"):
            return None
        if condition == "problem_only":
            return {
                "schema": SIM_SCHEMA,
                "mode": "problem_only",
                "problems": [
                    {
                        "id": p.id,
                        "name": p.name,
                        "opened_round": p.opened_round,
                    }
                    for p in self.problems
                ],
            }
        return self.to_dict()

    def render_for_prompt(
        self,
        condition: str,
        current_domain: str = "",
        current_benchmark: str = "",
        current_policy: str = "",
    ) -> str:
        """Render complete SIM + Appendix D.2 guidance for Proposer/Selector prompts."""
        view = self.project_view(condition)
        if view is None:
            return ""
        lines: list[str] = [
            "=== SELF-IMPROVEMENT MEMORY (SIM) ===",
            f"Condition: {condition}",
        ]
        if current_domain or current_benchmark or current_policy:
            lines.append(
                f"Current setting: domain={current_domain or 'unspecified'}, "
                f"benchmark={current_benchmark or 'unspecified'}, "
                f"policy={current_policy or 'unspecified'}"
            )
        lines.append("")
        lines.append("Guidance for using SIM (Appendix D.2):")
        lines.extend(APPENDIX_D2_GUIDANCE)
        lines.append("")
        if not self.problems:
            lines.append("Recorded SIM entries: (empty — no prior accepted edits yet)")
        else:
            lines.append("Complete SIM record (untruncated):")
            lines.append(json.dumps(view, indent=2, ensure_ascii=False))
        lines.append("=== END SELF-IMPROVEMENT MEMORY ===")
        return "\n".join(lines)

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "schema": SIM_SCHEMA,
            "next_id": int(self.next_id),
        }
        if self.carried_from is not None:
            out["carried_from"] = deepcopy(self.carried_from)
        out["aliases"] = dict(sorted(self.aliases.items()))
        out["problems"] = [p.to_dict() for p in self.problems]
        return out

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "SelfImprovementMemory":
        schema = data.get("schema", SIM_SCHEMA)
        if schema != SIM_SCHEMA:
            raise ValueError(f"unsupported SIM schema: {schema!r}")
        problems = [SIMProblem.from_dict(p) for p in (data.get("problems") or [])]
        max_num = 0
        for p in problems:
            m = re.fullmatch(r"P(\d+)", p.id)
            if m:
                max_num = max(max_num, int(m.group(1)))
        for k in (data.get("aliases") or {}):
            m = re.fullmatch(r"P(\d+)", str(k))
            if m:
                max_num = max(max_num, int(m.group(1)))
        next_id = max(int(data.get("next_id", max_num + 1)), max_num + 1)
        return cls(
            next_id=next_id,
            carried_from=data.get("carried_from"),
            aliases=dict(data.get("aliases") or {}),
            problems=problems,
        )

    def sha256(self) -> str:
        raw = json.dumps(self.to_dict(), sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")
        return hashlib.sha256(raw).hexdigest()

    def total_attempts(self) -> int:
        return sum(len(p.attempts) for p in self.problems)

    def save(self, path: Path, workspace_dir: Path | None = None) -> Path:
        """Persist SIM as a single JSON file outside the agent workspace."""
        dest = Path(path)
        _assert_path_safe(dest, workspace_dir=workspace_dir)
        dest.parent.mkdir(parents=True, exist_ok=True)
        payload = (json.dumps(self.to_dict(), indent=2, ensure_ascii=False, allow_nan=False) + "\n").encode("utf-8")
        tmp = dest.parent / f".{dest.name}.tmp.{os.getpid()}"
        if tmp.is_symlink():
            raise ValueError(f"refusing symlink temp path: {tmp}")
        flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_NOFOLLOW", 0)
        fd = os.open(str(tmp), flags, 0o600)
        try:
            os.write(fd, payload)
            os.fsync(fd)
        finally:
            os.close(fd)
        os.replace(str(tmp), str(dest))
        return dest

    @classmethod
    def load(cls, path: Path, workspace_dir: Path | None = None) -> "SelfImprovementMemory":
        src = Path(path)
        _assert_path_safe(src, workspace_dir=workspace_dir)
        raw = json.loads(src.read_text(encoding="utf-8"))
        return cls.from_dict(raw)
