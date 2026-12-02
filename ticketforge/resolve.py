"""Stage 9 -- resolve: the fix / re-test / re-review / re-gate loop.

When the quality gate refuses a change, the factory does not stop: it runs the
quality cycle again, at most :data:`MAX_ATTEMPTS` times, and stops at the first
**PASS**.

Each attempt performs the full cycle -- regenerate the tests, run them, review
the sandbox, evaluate the gate -- and records what happened.  Between two
attempts a *bounded auto-remediation policy* is applied:

* ``trailing_whitespace`` -> strip the trailing blanks;
* ``missing_final_newline`` -> terminate the file with a newline;
* ``unused_import`` -> delete the import line, but only if the file still
  compiles afterwards (the original text is restored if it does not).

Anything else -- a long line, a ``TODO`` marker, a bare ``except``, a compile
error -- is reported as *manual*: the loop never guesses a fix it cannot prove.
"""

from __future__ import annotations

import py_compile
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ticketforge.common import Journal, Ticket, write_json
from ticketforge.gate import GateVerdict, evaluate, save_gate
from ticketforge.intake import load_ticket_artifact
from ticketforge.plan import Plan, load_plan_artifact
from ticketforge.review import Review, review_workdir, save_review
from ticketforge.testgen import TestResults, generate_tests, run_tests, save_test_results

#: Maximum number of quality cycles before the change is refused.
MAX_ATTEMPTS: int = 3

#: Findings the auto-remediation policy knows how to fix.
AUTO_FIXABLE_RULES: tuple[str, ...] = ("trailing_whitespace", "missing_final_newline", "unused_import")


@dataclass(slots=True)
class ResolveState:
    """Everything the resolve loop needs to start over."""

    ticket: Ticket
    plan: Plan
    workdir: Path
    attempt: int = 1
    history: list[dict[str, Any]] = field(default_factory=list)


@dataclass(slots=True)
class ResolveAttempt:
    """One quality cycle of the loop."""

    attempt: int
    verdict: str
    score: float
    passed: bool
    blocking_failures: list[str] = field(default_factory=list)
    actions: list[str] = field(default_factory=list)
    tests: dict[str, int] = field(default_factory=dict)
    detail: str = ""

    def to_dict(self) -> dict[str, Any]:
        """Return a JSON-serialisable representation."""
        return {
            "attempt": self.attempt,
            "verdict": self.verdict,
            "score": round(self.score, 2),
            "passed": self.passed,
            "blocking_failures": list(self.blocking_failures),
            "actions": list(self.actions),
            "tests": dict(self.tests),
            "detail": self.detail,
        }


@dataclass(slots=True)
class ResolveOutcome:
    """Stage 9 artifact: what the loop achieved."""

    attempts_used: int
    passed: bool
    verdict: GateVerdict
    attempts: list[ResolveAttempt] = field(default_factory=list)

    @property
    def exit_code(self) -> int:
        """Process exit code implied by the outcome."""
        return 0 if self.passed else 3

    def to_dict(self) -> dict[str, Any]:
        """Return a JSON-serialisable representation."""
        return {
            "attempts_used": self.attempts_used,
            "passed": self.passed,
            "final_verdict": self.verdict.verdict,
            "final_score": round(self.verdict.score, 2),
            "attempts": [attempt.to_dict() for attempt in self.attempts],
        }


def _compiles(path: Path) -> bool:
    """Return ``True`` when ``path`` still compiles after a remediation."""
    with tempfile.TemporaryDirectory(prefix="ticketforge-resolve-") as tmp:
        target = Path(tmp) / (path.stem + ".pyc")
        try:
            py_compile.compile(str(path), doraise=True, cfile=str(target))
        except py_compile.PyCompileError:
            return False
        except (OSError, ValueError):  # pragma: no cover - defensive
            return False
    return True


def auto_fix(workdir: Path, review: Review, *, repo_subdir: str = "repo", test_subdir: str = "tests") -> list[str]:
    """Apply the bounded auto-remediation policy and describe what was done."""
    workdir = Path(workdir)
    by_file: dict[str, list[Any]] = {}
    for finding in review.findings:
        if finding.rule in AUTO_FIXABLE_RULES:
            by_file.setdefault(finding.file, []).append(finding)
    actions: list[str] = []
    for rel in sorted(by_file):
        path = workdir / rel
        if not path.is_file():
            continue
        findings = by_file[rel]
        rules = {finding.rule for finding in findings}
        try:
            original = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):  # pragma: no cover - defensive
            continue
        updated = original
        if "trailing_whitespace" in rules:
            updated = "\n".join(line.rstrip() for line in updated.split("\n"))
        if "missing_final_newline" in rules and updated and not updated.endswith("\n"):
            updated += "\n"
        if "unused_import" in rules:
            drop = {finding.line for finding in findings if finding.rule == "unused_import"}
            kept = [line for number, line in enumerate(updated.split("\n"), start=1) if number not in drop]
            candidate = "\n".join(kept)
            if candidate != updated:
                path.write_text(candidate, encoding="utf-8")
                if _compiles(path):
                    updated = candidate
                else:
                    path.write_text(original, encoding="utf-8")
        if updated != original:
            path.write_text(updated, encoding="utf-8")
            actions.append(
                f"{rel}: " + ", ".join(sorted(rules)) + f" ({len(findings)} finding(s))"
            )
    return actions


def _cycle(
    state: ResolveState,
    *,
    repo_subdir: str,
    test_subdir: str,
) -> tuple[Review, TestResults, GateVerdict, list[Any]]:
    """Run one quality cycle: testgen, tests, review, gate."""
    workdir = Path(state.workdir)
    generate_tests(state.plan, workdir, repo_subdir=repo_subdir, test_subdir=test_subdir)
    results = run_tests(workdir, repo_subdir=repo_subdir, test_subdir=test_subdir)
    save_test_results(results, workdir)
    review = review_workdir(workdir, subdirs=(repo_subdir, test_subdir), ticket_id=state.ticket.id)
    save_review(review, workdir)
    verdict = evaluate(state.ticket, state.plan, review, results)
    save_gate(verdict, workdir)
    return review, results, verdict, list(review.findings)


def resolve_loop(
    state: ResolveState,
    workdir: Path,
    attempt: int = 1,
    *,
    max_attempts: int = MAX_ATTEMPTS,
    repo_subdir: str = "repo",
    test_subdir: str = "tests",
    journal: Journal | None = None,
) -> ResolveOutcome:
    """Re-run the quality cycle until the gate passes or attempts run out.

    Args:
        state: Ticket, plan and working directory to resolve.
        workdir: Working directory (kept for signature symmetry with the other
            stages; ``state.workdir`` is used).
        attempt: Attempt number to start from, ``1`` for a fresh run.
        max_attempts: Hard stop, never more than :data:`MAX_ATTEMPTS`.
        repo_subdir: Sandbox sub-directory holding the repository snapshot.
        test_subdir: Sub-directory holding the generated tests.

    Returns:
        A :class:`ResolveOutcome` with the number of attempts used, the attempt
        log and the final verdict.
    """
    limit = max(1, min(int(max_attempts), MAX_ATTEMPTS))
    attempts: list[ResolveAttempt] = []
    verdict: GateVerdict | None = None
    current = max(1, int(attempt))

    while current <= limit:
        review, results, verdict, _ = _cycle(
            state,
            repo_subdir=repo_subdir,
            test_subdir=test_subdir,
        )
        manual = [
            finding for finding in review.findings if finding.rule not in AUTO_FIXABLE_RULES
        ]
        actions: list[str] = []
        if verdict.passed:
            attempts.append(
                ResolveAttempt(
                    attempt=current,
                    verdict=verdict.verdict,
                    score=verdict.score,
                    passed=True,
                    tests={
                        "total": results.total,
                        "passed": results.passed,
                        "failures": results.failures,
                        "errors": results.errors,
                    },
                    detail="the gate accepted the change",
                )
            )
            break
        if current >= limit:
            attempts.append(
                ResolveAttempt(
                    attempt=current,
                    verdict=verdict.verdict,
                    score=verdict.score,
                    passed=False,
                    blocking_failures=verdict.blocking_failures,
                    tests={
                        "total": results.total,
                        "passed": results.passed,
                        "failures": results.failures,
                        "errors": results.errors,
                    },
                    detail="last attempt: the gate still refuses the change",
                )
            )
            break
        actions = auto_fix(state.workdir, review, repo_subdir=repo_subdir, test_subdir=test_subdir)
        if not actions:
            attempts.append(
                ResolveAttempt(
                    attempt=current,
                    verdict=verdict.verdict,
                    score=verdict.score,
                    passed=False,
                    blocking_failures=verdict.blocking_failures,
                    actions=["no auto-remediable finding; the remaining work is manual"],
                    tests={
                        "total": results.total,
                        "passed": results.passed,
                        "failures": results.failures,
                        "errors": results.errors,
                    },
                    detail=(
                        "the loop stopped early: "
                        + (", ".join(sorted({finding.rule for finding in manual})) or "nothing to fix")
                    ),
                )
            )
            break
        attempts.append(
            ResolveAttempt(
                attempt=current,
                verdict=verdict.verdict,
                score=verdict.score,
                passed=False,
                blocking_failures=verdict.blocking_failures,
                actions=actions,
                tests={
                    "total": results.total,
                    "passed": results.passed,
                    "failures": results.failures,
                    "errors": results.errors,
                },
                detail="auto-remediation applied, running the next attempt",
            )
        )
        current += 1

    assert verdict is not None  # the loop always runs at least one cycle
    outcome = ResolveOutcome(attempts_used=len(attempts), passed=verdict.passed, verdict=verdict, attempts=attempts)
    state.attempt = len(attempts)
    state.history = [attempt.to_dict() for attempt in attempts]
    if journal is not None:
        journal.log(
            "resolve",
            ticket_id=state.ticket.id,
            attempts=outcome.attempts_used,
            verdict=verdict.verdict,
            score=round(verdict.score, 2),
        )
    return outcome


def load_resolve_state(workdir: Path) -> ResolveState:
    """Rebuild a :class:`ResolveState` from the artifacts of a working directory."""
    workdir = Path(workdir)
    return ResolveState(
        ticket=load_ticket_artifact(workdir),
        plan=load_plan_artifact(workdir),
        workdir=workdir,
    )


def save_resolve(outcome: ResolveOutcome, workdir: Path) -> Path:
    """Write ``resolve.json`` and ``resolve.md`` into ``workdir``."""
    base = Path(workdir)
    base.mkdir(parents=True, exist_ok=True)
    json_path = write_json(base / "resolve.json", outcome.to_dict())
    lines: list[str] = [
        "# Resolve loop",
        "",
        f"- Attempts used: **{outcome.attempts_used}** of {MAX_ATTEMPTS}",
        f"- Final verdict: **{outcome.verdict.verdict}** (score {outcome.verdict.score:.2f}/100)",
        "",
    ]
    for attempt in outcome.attempts:
        lines.append(f"## Attempt {attempt.attempt}")
        lines.append("")
        lines.append(f"- Verdict: {attempt.verdict} (score {attempt.score:.2f})")
        if attempt.blocking_failures:
            lines.append(f"- Blocking failures: {', '.join(attempt.blocking_failures)}")
        if attempt.actions:
            lines.append("- Actions:")
            lines.extend(f"  - {action}" for action in attempt.actions)
        lines.append(f"- Tests: {attempt.tests}")
        lines.append(f"- Detail: {attempt.detail}")
        lines.append("")
    (base / "resolve.md").write_text("\n".join(lines), encoding="utf-8")
    return json_path


def resolve_stage(
    ticket: Ticket,
    plan: Plan,
    workdir: Path,
    *,
    repo_subdir: str = "repo",
    test_subdir: str = "tests",
    journal: Journal | None = None,
) -> ResolveOutcome:
    """Run the resolve loop from scratch and persist its artifacts."""
    state = ResolveState(ticket=ticket, plan=plan, workdir=workdir)
    outcome = resolve_loop(
        state,
        workdir,
        1,
        repo_subdir=repo_subdir,
        test_subdir=test_subdir,
        journal=journal,
    )
    save_resolve(outcome, workdir)
    return outcome