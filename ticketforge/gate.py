"""Stage 7 -- the quality gate: the verdict is computed, never written.

A verdict is the deterministic output of :func:`evaluate`; nothing in this module
can be told "PASS".  Three rules can refuse a change:

1. **an error finding** in the local review (the code does not compile);
2. **a failing or erroring test** in the generated suite;
3. **a score below** :data:`PASS_THRESHOLD`.

The score is a documented linear penalty::

    score = clamp(100
                  - 10 * error_findings
                  -  5 * warning_findings
                  -  1 * info_findings
                  - 40 * failed_test_ratio, 0, 100)

where ``failed_test_ratio`` is ``(failures + errors) / total_tests`` (``0`` when
no test was generated, which is legitimate for a docs-only ticket).  The weights
make an error finding or a single failing test in a three-test suite decisive on
their own, while a roomful of ``info`` findings never refuses a change.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Sequence

from ticketforge.common import Journal, utc_now, write_json
from ticketforge.plan import Plan
from ticketforge.review import Review
from ticketforge.testgen import TestResults

#: Minimum score a change has to reach.
PASS_THRESHOLD: float = 80.0

#: Penalties applied to the base score of 100.
PENALTY_ERROR: float = 10.0
PENALTY_WARNING: float = 5.0
PENALTY_INFO: float = 1.0
PENALTY_TEST_FAILURE_RATIO: float = 40.0

VERDICT_PASS: str = "PASS"
VERDICT_FAIL: str = "FAIL"


@dataclass(slots=True)
class GateCheck:
    """One evaluated check."""

    name: str
    passed: bool
    detail: str
    blocking: bool = True

    def to_dict(self) -> dict[str, Any]:
        """Return a JSON-serialisable representation."""
        return {
            "name": self.name,
            "passed": self.passed,
            "detail": self.detail,
            "blocking": self.blocking,
        }


@dataclass(slots=True)
class GateVerdict:
    """Stage 7 artifact: the computed verdict of the quality gate."""

    passed: bool
    score: float
    verdict: str
    checks: list[GateCheck]
    ticket_id: str = ""
    error_findings: int = 0
    warning_findings: int = 0
    info_findings: int = 0
    total_tests: int = 0
    failed_tests: int = 0
    failed_test_ratio: float = 0.0
    created_at: str = ""

    def to_dict(self) -> dict[str, Any]:
        """Return a JSON-serialisable representation."""
        return {
            "ticket_id": self.ticket_id,
            "created_at": self.created_at,
            "passed": self.passed,
            "verdict": self.verdict,
            "score": round(self.score, 2),
            "error_findings": self.error_findings,
            "warning_findings": self.warning_findings,
            "info_findings": self.info_findings,
            "total_tests": self.total_tests,
            "failed_tests": self.failed_tests,
            "failed_test_ratio": round(self.failed_test_ratio, 4),
            "checks": [check.to_dict() for check in self.checks],
        }

    @classmethod
    def from_dict(cls, data: Any) -> GateVerdict:
        """Rebuild a verdict from its JSON representation."""
        return cls(
            passed=bool(data.get("passed", False)),
            score=float(data.get("score", 0.0) or 0.0),
            verdict=str(data.get("verdict", VERDICT_FAIL)),
            checks=[
                GateCheck(
                    name=str(check.get("name", "")),
                    passed=bool(check.get("passed", False)),
                    detail=str(check.get("detail", "")),
                    blocking=bool(check.get("blocking", True)),
                )
                for check in data.get("checks", [])
            ],
            ticket_id=str(data.get("ticket_id", "")),
            error_findings=int(data.get("error_findings", 0) or 0),
            warning_findings=int(data.get("warning_findings", 0) or 0),
            info_findings=int(data.get("info_findings", 0) or 0),
            total_tests=int(data.get("total_tests", 0) or 0),
            failed_tests=int(data.get("failed_tests", 0) or 0),
            failed_test_ratio=float(data.get("failed_test_ratio", 0.0) or 0.0),
            created_at=str(data.get("created_at", "")),
        )

    @property
    def blocking_failures(self) -> list[str]:
        """Names of the blocking checks that did not pass."""
        return [check.name for check in self.checks if check.blocking and not check.passed]


def compute_score(
    error_findings: int,
    warning_findings: int,
    info_findings: int,
    failed_test_ratio: float,
) -> float:
    """Return the gate score for the given counts, clamped to ``[0, 100]``."""
    penalty = (
        PENALTY_ERROR * error_findings
        + PENALTY_WARNING * warning_findings
        + PENALTY_INFO * info_findings
        + PENALTY_TEST_FAILURE_RATIO * max(0.0, min(1.0, failed_test_ratio))
    )
    return max(0.0, min(100.0, 100.0 - penalty))


def evaluate(
    ticket: Any,
    plan: Plan | None = None,
    review: Review | None = None,
    test_results: TestResults | None = None,
    changes: Sequence[Any] | None = None,
) -> GateVerdict:
    """Compute the quality gate verdict for one pipeline state.

    Args:
        ticket: The ticket, used only for reporting.
        plan: The implementation plan, used by the informational checks.
        review: The local review; ``None`` means "no review ran" and counts zero
            finding.
        test_results: The generated test suite outcome; ``None`` or an empty run
            counts as no test at all.
        changes: The applied changes, used by the informational "plan applied"
            check.

    Returns:
        A :class:`GateVerdict`; ``passed`` is ``True`` only when every blocking
        check passes.
    """
    ticket_id = str(getattr(ticket, "id", "") or "")
    errors = review.errors if review is not None else 0
    warnings = review.warnings if review is not None else 0
    infos = review.infos if review is not None else 0
    total_tests = test_results.total if test_results is not None else 0
    failed_tests = (test_results.failures + test_results.errors) if test_results is not None else 0
    failed_ratio = test_results.failed_ratio if test_results is not None else 0.0
    score = compute_score(errors, warnings, infos, failed_ratio)

    checks: list[GateCheck] = [
        GateCheck(
            name="no_error_findings",
            passed=errors == 0,
            detail=f"{errors} error finding(s) in the local review" if errors else "no error finding",
            blocking=True,
        ),
        GateCheck(
            name="tests_passing",
            passed=failed_tests == 0,
            detail=(
                f"{failed_tests} failing or erroring test(s) out of {total_tests}"
                if failed_tests
                else (f"{total_tests} test(s) passed" if total_tests else "no test was generated (docs or chore ticket)")
            ),
            blocking=True,
        ),
        GateCheck(
            name="score_threshold",
            passed=score >= PASS_THRESHOLD,
            detail=f"score {score:.2f} vs threshold {PASS_THRESHOLD:.2f}",
            blocking=True,
        ),
    ]

    if changes is None:
        applied_detail = "no change log was supplied to the gate"
        applied = True
    else:
        applied_count = sum(
            1 for change in changes if str(getattr(change, "status", "")) == "applied"
        )
        rejected = [
            change for change in changes if str(getattr(change, "status", "")) in ("rejected", "failed")
        ]
        applied = not rejected
        applied_detail = (
            f"{applied_count} change(s) applied"
            if not rejected
            else f"{len(rejected)} change(s) rejected: " + "; ".join(
                f"{change.path}: {change.detail}" for change in rejected[:3]
            )
        )
    checks.append(GateCheck(name="plan_changes_applied", passed=applied, detail=applied_detail, blocking=False))

    if plan is None:
        documented = True
        documented_detail = "no plan was supplied to the gate"
    else:
        missing = [step.id for step in plan.steps if not step.acceptance]
        documented = not missing
        documented_detail = (
            f"every one of the {len(plan.steps)} step(s) carries acceptance criteria"
            if documented
            else f"step(s) without acceptance criteria: {', '.join(missing)}"
        )
    checks.append(
        GateCheck(name="acceptance_criteria_documented", passed=documented, detail=documented_detail, blocking=False)
    )
    checks.append(
        GateCheck(
            name="review_scope",
            passed=review is None or bool(review.files_scanned),
            detail=(
                f"{len(review.files_scanned)} file(s) reviewed" if review is not None else "no review was supplied"
            ),
            blocking=False,
        )
    )

    passed = all(check.passed for check in checks if check.blocking)
    return GateVerdict(
        passed=passed,
        score=score,
        verdict=VERDICT_PASS if passed else VERDICT_FAIL,
        checks=checks,
        ticket_id=ticket_id,
        error_findings=errors,
        warning_findings=warnings,
        info_findings=infos,
        total_tests=total_tests,
        failed_tests=failed_tests,
        failed_test_ratio=failed_ratio,
        created_at=utc_now(),
    )


def gate_markdown(verdict: GateVerdict) -> str:
    """Render the verdict as a Markdown report."""
    lines: list[str] = [
        "# Quality gate",
        "",
        f"- Ticket: `{verdict.ticket_id or 'n/a'}`",
        f"- Generated: {verdict.created_at}",
        f"- Verdict: **{verdict.verdict}**",
        f"- Score: **{verdict.score:.2f} / 100** (threshold {PASS_THRESHOLD:.0f})",
        "",
        "| Check | Blocking | Result | Detail |",
        "| --- | --- | --- | --- |",
    ]
    for check in verdict.checks:
        lines.append(
            f"| `{check.name}` | {'yes' if check.blocking else 'no'} | "
            f"{'pass' if check.passed else 'fail'} | {check.detail} |"
        )
    lines.append("")
    return "\n".join(lines)


def save_gate(verdict: GateVerdict, workdir: Path) -> Path:
    """Write ``gate.json`` into ``workdir`` and return its path."""
    base = Path(workdir)
    json_path = write_json(base / "gate.json", verdict.to_dict())
    (base / "gate.md").write_text(gate_markdown(verdict), encoding="utf-8")
    return json_path


def load_gate_artifact(workdir: Path) -> GateVerdict:
    """Load a previously saved ``gate.json``."""
    from ticketforge.common import read_json

    target = Path(workdir) / "gate.json"
    if not target.exists():
        raise FileNotFoundError(f"missing artifact {target}: run the gate stage first")
    return GateVerdict.from_dict(read_json(target))


def evaluate_and_save(
    ticket: Any,
    plan: Plan | None,
    review: Review | None,
    test_results: TestResults | None,
    workdir: Path,
    changes: Sequence[Any] | None = None,
    *,
    journal: Journal | None = None,
) -> GateVerdict:
    """Evaluate the gate, persist its artifacts and return the verdict."""
    verdict = evaluate(ticket, plan, review, test_results, changes)
    artifact = save_gate(verdict, workdir)
    if journal is not None:
        journal.log(
            "gate",
            ticket_id=verdict.ticket_id,
            verdict=verdict.verdict,
            score=round(verdict.score, 2),
            failed_checks=verdict.blocking_failures,
            artifact=str(artifact),
        )
    return verdict