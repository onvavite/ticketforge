"""The pipeline orchestrator: intake -> ... -> monitor.

:func:`execute_pipeline` chains the ten stages, records one
:class:`PipelineStep` per stage (with its status and duration), writes
``pipeline_report.json`` and returns the process exit code the CLI has to use:

* ``0`` (:data:`EXIT_OK`) -- every stage ran and the quality gate passed;
* ``3`` (:data:`EXIT_GATE_REFUSED`) -- the gate still refuses the change after
  the resolve loop;
* ``1`` (:data:`EXIT_ERROR`) -- a stage failed, or the synthetic monitoring
  found a broken delivery.

The original repository is never modified: the ``implement`` stage works on a
snapshot copy placed in ``<workdir>/repo``.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping, Sequence

from ticketforge.common import (
    EXIT_ERROR,
    EXIT_GATE_REFUSED,
    EXIT_OK,
    STAGE_ERROR,
    STAGE_OK,
    STAGE_REFUSED,
    STAGE_SKIPPED,
    Journal,
    Ticket,
    ensure_dir,
    utc_now,
    write_json,
)
from ticketforge.gate import GateVerdict, evaluate, save_gate
from ticketforge.implement import Change, apply_plan, snapshot_repo, write_changes
from ticketforge.intake import intake_from_file, intake_ticket, write_ticket
from ticketforge.investigate import Investigation, investigate
from ticketforge.monitor import monitor_workdir
from ticketforge.plan import Plan, build_plan, save_plan
from ticketforge.pr import PullRequestDraft, build_pull_request, save_pr_description
from ticketforge.resolve import ResolveOutcome, ResolveState, resolve_loop, save_resolve
from ticketforge.review import Review, review_stage
from ticketforge.testgen import GeneratedTestFile, TestResults, generate_tests, run_tests, save_test_results

#: Name of every stage, in pipeline order.
STAGE_NAMES: tuple[str, ...] = (
    "intake",
    "investigate",
    "plan",
    "implement",
    "testgen",
    "review",
    "gate",
    "pr",
    "resolve",
    "monitor",
)


@dataclass(slots=True)
class PipelineStep:
    """One stage of a pipeline run."""

    name: str
    status: str
    duration_s: float
    detail: str = ""
    artifacts: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        """Return a JSON-serialisable representation."""
        return {
            "name": self.name,
            "status": self.status,
            "duration_s": round(self.duration_s, 4),
            "detail": self.detail,
            "artifacts": list(self.artifacts),
        }


@dataclass(slots=True)
class PipelineReport:
    """The whole run, serialised as ``pipeline_report.json``."""

    ticket_id: str
    workdir: str
    repo_dir: str
    exit_code: int
    steps: list[PipelineStep] = field(default_factory=list)
    gate_verdict: str = ""
    gate_score: float = 0.0
    attempts_used: int = 0
    started_at: str = ""
    finished_at: str = ""
    duration_s: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        """Return a JSON-serialisable representation."""
        return {
            "ticket_id": self.ticket_id,
            "workdir": self.workdir,
            "repo_dir": self.repo_dir,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "duration_s": round(self.duration_s, 4),
            "exit_code": self.exit_code,
            "gate_verdict": self.gate_verdict,
            "gate_score": round(self.gate_score, 2),
            "attempts_used": self.attempts_used,
            "stages": [step.to_dict() for step in self.steps],
        }


def resolve_ticket_source(source: Any) -> Ticket:
    """Turn a ticket source into a :class:`Ticket`.

    Args:
        source: A :class:`Ticket`, a mapping, a path to a ``.json``/``.md`` ticket
            file, or the inline Markdown/JSON text of a ticket.

    Raises:
        IntakeError: When the source cannot be parsed or validated.
    """
    if isinstance(source, Ticket):
        return source
    if isinstance(source, Mapping):
        return intake_ticket(source)
    text = str(source)
    candidate = Path(text).expanduser()
    if candidate.exists() and candidate.is_file():
        return intake_from_file(candidate)
    return intake_ticket(text)


def pipeline_markdown(report: PipelineReport) -> str:
    """Render the pipeline report as Markdown."""
    lines: list[str] = [
        "# TicketForge pipeline report",
        "",
        f"- Ticket: `{report.ticket_id}`",
        f"- Repository: `{report.repo_dir}`",
        f"- Working directory: `{report.workdir}`",
        f"- Started: {report.started_at}",
        f"- Finished: {report.finished_at} ({report.duration_s:.2f}s)",
        f"- Exit code: **{report.exit_code}**",
        f"- Quality gate: **{report.gate_verdict}** (score {report.gate_score:.2f})",
        f"- Resolve attempts: {report.attempts_used}",
        "",
        "| Stage | Status | Duration | Detail |",
        "| --- | --- | --- | --- |",
    ]
    for step in report.steps:
        lines.append(f"| {step.name} | {step.status} | {step.duration_s:.3f}s | {step.detail} |")
    lines.append("")
    return "\n".join(lines)


def save_pipeline_report(report: PipelineReport, workdir: Path) -> Path:
    """Write ``pipeline_report.json`` and ``.md`` into ``workdir``."""
    base = ensure_dir(Path(workdir))
    json_path = write_json(base / "pipeline_report.json", report.to_dict())
    (base / "pipeline_report.md").write_text(pipeline_markdown(report), encoding="utf-8")
    return json_path


def execute_pipeline(
    ticket_source: Any,
    workdir: Path,
    repo_dir: Path | None = None,
    *,
    max_attempts: int = 3,
    timeout: float = 120.0,
) -> PipelineReport:
    """Run the ten stages of the factory and return the full report.

    Args:
        ticket_source: Ticket path, inline text, mapping or :class:`Ticket`.
        workdir: Working directory that receives every artifact.
        repo_dir: Repository to work on; required for the code stages.
        max_attempts: Maximum resolve attempts (hard-capped at 3).
        timeout: Seconds granted to each generated test run.

    Returns:
        A :class:`PipelineReport`; its ``exit_code`` follows the rules of
        :mod:`ticketforge.common`.
    """
    workdir = ensure_dir(Path(workdir))
    journal = Journal(workdir / "journal.jsonl")
    report = PipelineReport(
        ticket_id="",
        workdir=str(workdir),
        repo_dir=str(repo_dir or ""),
        exit_code=EXIT_ERROR,
        started_at=utc_now(),
    )
    steps: list[PipelineStep] = []
    started = time.perf_counter()
    ticket: Ticket | None = None
    investigation: Investigation | None = None
    plan: Plan | None = None
    changes: list[Change] = []
    tests: list[GeneratedTestFile] = []
    results: TestResults = TestResults()
    review: Review | None = None
    verdict: GateVerdict | None = None
    draft: PullRequestDraft | None = None
    outcome: ResolveOutcome | None = None

    def record(name: str, status: str, duration: float, detail: str, artifacts: Sequence[str] = ()) -> None:
        """Append one stage result and journal it."""
        steps.append(
            PipelineStep(name=name, status=status, duration_s=duration, detail=detail, artifacts=list(artifacts))
        )
        journal.log(name, status=status, detail=detail, duration_s=round(duration, 4))

    def failed(name: str, exc: BaseException, stage_started: float) -> None:
        """Record a stage that raised."""
        record(name, STAGE_ERROR, time.perf_counter() - stage_started, f"{type(exc).__name__}: {exc}")

    def finish(exit_code: int) -> PipelineReport:
        """Seal the report (timestamps, artifacts) and return it."""
        report.exit_code = exit_code
        report.steps = steps
        if verdict is not None:
            report.gate_verdict = verdict.verdict
            report.gate_score = verdict.score
        report.finished_at = utc_now()
        report.duration_s = time.perf_counter() - started
        journal.log(
            "pipeline",
            ticket_id=report.ticket_id,
            exit_code=exit_code,
            gate_verdict=report.gate_verdict,
            duration_s=round(report.duration_s, 4),
        )
        # The monitor stage writes a draft report so that its own artifact check
        # can pass; seal it here with the final exit code and timestamps.
        save_pipeline_report(report, workdir)
        return report

    # 1 -- intake ---------------------------------------------------------- #
    stage_started = time.perf_counter()
    try:
        ticket = resolve_ticket_source(ticket_source)
        artifact = write_ticket(ticket, workdir, journal=journal)
        report.ticket_id = ticket.id
        record(
            "intake",
            STAGE_OK,
            time.perf_counter() - stage_started,
            f"ticket {ticket.id} ({ticket.kind}, {ticket.priority}) parsed from {ticket.source or 'inline'}",
            [str(artifact)],
        )
    except Exception as exc:  # noqa: BLE001 - recorded, never raised
        failed("intake", exc, stage_started)
        return finish(EXIT_ERROR)

    if repo_dir is None:
        record(
            "investigate",
            STAGE_SKIPPED,
            0.0,
            "no repository directory was given (--repo)",
        )
        return finish(EXIT_ERROR)

    # 2 -- investigate ----------------------------------------------------- #
    stage_started = time.perf_counter()
    try:
        repo_path = Path(repo_dir)
        if not repo_path.is_dir():
            # A missing repository is a hard error: no code stage can run on it.
            raise FileNotFoundError(f"repository directory not found: {repo_path}")
        investigation = investigate(ticket, repo_path, workdir, journal=journal)
        record(
            "investigate",
            STAGE_OK,
            time.perf_counter() - stage_started,
            investigation.summary,
            [str(workdir / "investigation.json"), str(workdir / "investigation.md")],
        )
    except Exception as exc:  # noqa: BLE001
        failed("investigate", exc, stage_started)
        return finish(EXIT_ERROR)

    # 3 -- plan ------------------------------------------------------------ #
    stage_started = time.perf_counter()
    try:
        plan = build_plan(ticket, investigation, Path(repo_dir))
        json_path, md_path = save_plan(plan, workdir)
        journal.log("plan", ticket_id=ticket.id, steps=len(plan.steps), artifacts=[str(json_path), str(md_path)])
        record(
            "plan",
            STAGE_OK,
            time.perf_counter() - stage_started,
            plan.summary,
            [str(json_path), str(md_path)],
        )
    except Exception as exc:  # noqa: BLE001
        failed("plan", exc, stage_started)
        return finish(EXIT_ERROR)

    # 4 -- implement ------------------------------------------------------- #
    stage_started = time.perf_counter()
    try:
        snapshot = snapshot_repo(Path(repo_dir), workdir)
        changes = apply_plan(plan, workdir)
        artifact = write_changes(changes, workdir)
        applied = sum(1 for change in changes if change.status == "applied")
        journal.log("implement", ticket_id=ticket.id, applied=applied, changes=len(changes), artifact=str(artifact))
        record(
            "implement",
            STAGE_OK,
            time.perf_counter() - stage_started,
            f"snapshot at {snapshot}; {applied} of {len(changes)} change(s) applied",
            [str(artifact)],
        )
    except Exception as exc:  # noqa: BLE001
        failed("implement", exc, stage_started)
        return finish(EXIT_ERROR)

    # 5 -- testgen --------------------------------------------------------- #
    stage_started = time.perf_counter()
    try:
        tests = generate_tests(plan, workdir)
        results = run_tests(workdir, timeout=timeout)
        save_test_results(results, workdir)
        journal.log(
            "testgen",
            ticket_id=ticket.id,
            files=[item.path for item in tests],
            total=results.total,
            failures=results.failures,
            errors=results.errors,
        )
        record(
            "testgen",
            STAGE_OK,
            time.perf_counter() - stage_started,
            f"{len(tests)} test file(s), {results.total} test(s), "
            f"{results.failures} failure(s), {results.errors} error(s)"
            + (f" -- {results.note}" if results.note else ""),
            [str(workdir / "test_results.json")] + [str(workdir / item.path) for item in tests],
        )
    except Exception as exc:  # noqa: BLE001
        failed("testgen", exc, stage_started)
        return finish(EXIT_ERROR)

    # 6 -- review ---------------------------------------------------------- #
    stage_started = time.perf_counter()
    try:
        # review_stage() persists review.json, review.md *and* the Qodo handoff
        # an external reviewer receives, so every run leaves all three behind.
        review = review_stage(ticket, workdir, journal=journal)
        record(
            "review",
            STAGE_OK,
            time.perf_counter() - stage_started,
            review.summary,
            [
                str(workdir / "review.json"),
                str(workdir / "review.md"),
                str(workdir / "qodo_handoff.md"),
            ],
        )
    except Exception as exc:  # noqa: BLE001
        failed("review", exc, stage_started)
        return finish(EXIT_ERROR)

    # 7 -- gate ------------------------------------------------------------ #
    stage_started = time.perf_counter()
    try:
        verdict = evaluate(ticket, plan, review, results, changes)
        save_gate(verdict, workdir)
        journal.log("gate", ticket_id=ticket.id, verdict=verdict.verdict, score=round(verdict.score, 2))
        record(
            "gate",
            STAGE_OK if verdict.passed else STAGE_REFUSED,
            time.perf_counter() - stage_started,
            f"{verdict.verdict} (score {verdict.score:.2f}/100)"
            + ("" if verdict.passed else "; blocking failures: " + ", ".join(verdict.blocking_failures)),
            [str(workdir / "gate.json")],
        )
    except Exception as exc:  # noqa: BLE001
        failed("gate", exc, stage_started)
        return finish(EXIT_ERROR)

    # 8 -- pr -------------------------------------------------------------- #
    stage_started = time.perf_counter()
    try:
        draft = build_pull_request(ticket, plan, review, results, verdict, changes)
        artifact = save_pr_description(draft.body, workdir)
        journal.log("pr", ticket_id=ticket.id, title=draft.title, artifact=str(artifact))
        record(
            "pr",
            STAGE_OK,
            time.perf_counter() - stage_started,
            f"{draft.title} ({len(draft.body)} characters, no pull request created)",
            [str(artifact)],
        )
    except Exception as exc:  # noqa: BLE001
        failed("pr", exc, stage_started)
        return finish(EXIT_ERROR)

    # 9 -- resolve (only when the gate refused) ---------------------------- #
    stage_started = time.perf_counter()
    if verdict.passed:
        record(
            "resolve",
            STAGE_SKIPPED,
            0.0,
            "the gate passed on the first attempt; the resolve loop was not needed",
        )
    else:
        try:
            state = ResolveState(ticket=ticket, plan=plan, workdir=workdir)  # type: ignore[arg-type]
            outcome = resolve_loop(state, workdir, 1, max_attempts=max_attempts, journal=journal)
            save_resolve(outcome, workdir)
            verdict = outcome.verdict
            if outcome.passed and draft is not None:
                # The verdict changed: refresh the pull request description.
                draft = build_pull_request(ticket, plan, review, results, verdict, changes)
                save_pr_description(draft.body, workdir)
            record(
                "resolve",
                STAGE_OK if outcome.passed else STAGE_REFUSED,
                time.perf_counter() - stage_started,
                f"{outcome.attempts_used} attempt(s) used, final verdict {verdict.verdict} "
                f"(score {verdict.score:.2f}/100)",
                [str(workdir / "resolve.json")],
            )
            report.attempts_used = outcome.attempts_used
        except Exception as exc:  # noqa: BLE001
            failed("resolve", exc, stage_started)
            return finish(EXIT_ERROR)

    # 10 -- monitor -------------------------------------------------------- #
    stage_started = time.perf_counter()
    try:
        # The monitor stage verifies that the pipeline report exists, so a draft
        # is written first; finish() overwrites it with the final timestamps.
        report.steps = steps
        save_pipeline_report(report, workdir)
        checks = monitor_workdir(workdir, include_pipeline=True, journal=journal)
        failed_checks = [check.name for check in checks if not check.passed]
        record(
            "monitor",
            STAGE_OK if not failed_checks else STAGE_ERROR,
            time.perf_counter() - stage_started,
            f"{len(checks) - len(failed_checks)}/{len(checks)} synthetic check(s) passed"
            + (f"; failed: {', '.join(failed_checks)}" if failed_checks else ""),
            [str(workdir / "monitor.json")],
        )
    except Exception as exc:  # noqa: BLE001
        failed("monitor", exc, stage_started)
        return finish(EXIT_ERROR)

    # -- final verdict ----------------------------------------------------- #
    gate_passed = verdict is not None and verdict.passed
    monitor_ok = steps[-1].status == STAGE_OK
    if not gate_passed:
        return finish(EXIT_GATE_REFUSED)
    if not monitor_ok:
        return finish(EXIT_ERROR)
    return finish(EXIT_OK)


def run_pipeline(
    ticket_source: Any,
    workdir: Path,
    repo_dir: Path | None = None,
    *,
    max_attempts: int = 3,
    timeout: float = 120.0,
) -> int:
    """Run the whole pipeline and return the process exit code.

    Returns:
        :data:`EXIT_OK` when every stage ran and the gate passed,
        :data:`EXIT_GATE_REFUSED` when the gate still refuses the change after the
        resolve loop, :data:`EXIT_ERROR` on any failure.
    """
    return execute_pipeline(
        ticket_source,
        workdir,
        repo_dir,
        max_attempts=max_attempts,
        timeout=timeout,
    ).exit_code