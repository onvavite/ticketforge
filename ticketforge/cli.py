"""The command line interface: ``python -m ticketforge <command> [options]``.

Every stage of the factory is reachable on its own, and ``run`` chains them all::

    python -m ticketforge intake --ticket examples/tickets/001-bug-login.json
    python -m ticketforge investigate --repo demo_app
    python -m ticketforge plan
    python -m ticketforge implement
    python -m ticketforge testgen --run
    python -m ticketforge review
    python -m ticketforge gate
    python -m ticketforge pr
    python -m ticketforge resolve
    python -m ticketforge monitor
    python -m ticketforge run --ticket examples/tickets/001-bug-login.json --repo demo_app

Global options: ``--workdir`` selects the artifact directory (default
``.ticketforge``) and ``--json`` switches every command to a machine readable
summary.  Exit codes are 0 (ok), 1 (error), 2 (usage) and 3 (gate refused).
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Sequence

from ticketforge import __version__
from ticketforge.common import (
    EXIT_ERROR,
    EXIT_GATE_REFUSED,
    EXIT_OK,
    EXIT_USAGE,
    ArtifactError,
    Journal,
    TicketForgeError,
)
from ticketforge.gate import evaluate, save_gate
from ticketforge.implement import apply_plan, write_changes
from ticketforge.intake import IntakeError, write_ticket
from ticketforge.investigate import investigate
from ticketforge.plan import build_plan, save_plan
from ticketforge.pr import build_pull_request, save_pr_description
from ticketforge.resolve import ResolveState, load_resolve_state, resolve_loop, save_resolve
from ticketforge.review import qodo_handoff, review_workdir, save_review
from ticketforge.run import execute_pipeline, resolve_ticket_source
from ticketforge.testgen import generate_tests, load_test_results, run_tests, save_test_results

#: Default artifact directory.
DEFAULT_WORKDIR: str = ".ticketforge"

#: Default repository used by the ``run`` command.
DEFAULT_REPO: str = "demo_app"


def _workdir(args: argparse.Namespace) -> Path:
    """Return the working directory of the current command."""
    return Path(getattr(args, "workdir", DEFAULT_WORKDIR)).expanduser()


def _repo(args: argparse.Namespace, default: str | None = None) -> Path:
    """Return the repository directory of the current command."""
    value = getattr(args, "repo", None) or default or "."
    return Path(value).expanduser()


def _emit(args: argparse.Namespace, payload: Any, lines: Sequence[str]) -> None:
    """Print either the JSON payload or the human readable lines."""
    if getattr(args, "json", False):
        print(json.dumps(payload, indent=2, ensure_ascii=False, default=str))
    else:
        for line in lines:
            print(line)


def _journal(args: argparse.Namespace) -> Journal:
    """Return the JSONL journal of the working directory."""
    return Journal(_workdir(args) / "journal.jsonl")


# --------------------------------------------------------------------------- #
# Command handlers
# --------------------------------------------------------------------------- #
def _cmd_intake(args: argparse.Namespace) -> int:
    """Parse a ticket and write ``ticket.json``."""
    try:
        ticket = resolve_ticket_source(args.ticket)
    except IntakeError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_ERROR
    artifact = write_ticket(ticket, _workdir(args), journal=_journal(args))
    _emit(
        args,
        {"ticket": ticket.to_dict(), "artifact": str(artifact)},
        [
            f"ticket {ticket.id}: {ticket.title}",
            f"  kind      : {ticket.kind}",
            f"  priority  : {ticket.priority}",
            f"  labels    : {', '.join(ticket.labels)}",
            f"  artifact  : {artifact}",
        ],
    )
    return EXIT_OK


def _cmd_investigate(args: argparse.Namespace) -> int:
    """Index a repository and search it with the ticket words."""
    workdir = _workdir(args)
    repo = _repo(args, default=str(workdir / "repo"))
    ticket = _load_ticket(args)
    investigation = investigate(ticket, repo, workdir, journal=_journal(args))
    _emit(
        args,
        {"investigation": investigation.to_dict()},
        [
            investigation.summary,
            "  files: " + (", ".join(investigation.relevant_files) or "none"),
        ],
    )
    return EXIT_OK


def _cmd_plan(args: argparse.Namespace) -> int:
    """Build the implementation plan."""
    workdir = _workdir(args)
    repo = _repo(args, default=str(workdir / "repo"))
    ticket = _load_ticket(args)
    investigation = _load_investigation(args, ticket, repo)
    plan = build_plan(ticket, investigation, repo)
    json_path, md_path = save_plan(plan, workdir)
    _journal(args).log("plan", ticket_id=ticket.id, steps=len(plan.steps))
    _emit(
        args,
        {"plan": plan.to_dict()},
        [plan.summary] + [f"  {step.id}. {step.title}" for step in plan.steps] + [f"  artifacts: {json_path}, {md_path}"],
    )
    return EXIT_OK


def _cmd_implement(args: argparse.Namespace) -> int:
    """Apply the declarative patches of the plan."""
    workdir = _workdir(args)
    plan = _load_plan(args)
    try:
        changes = apply_plan(plan, workdir)
    except (TicketForgeError, FileNotFoundError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_ERROR
    artifact = write_changes(changes, workdir)
    _emit(
        args,
        {"changes": [change.to_dict() for change in changes], "artifact": str(artifact)},
        [f"{sum(1 for c in changes if c.status == 'applied')} of {len(changes)} change(s) applied"]
        + [f"  [{change.status}] {change.path or '-'}: {change.detail}" for change in changes]
        + [f"  artifact: {artifact}"],
    )
    return EXIT_OK


def _cmd_testgen(args: argparse.Namespace) -> int:
    """Generate the unittest skeletons and optionally run them."""
    workdir = _workdir(args)
    plan = _load_plan(args)
    generated = generate_tests(plan, workdir)
    results = None
    if not args.no_run:
        results = run_tests(workdir, timeout=float(args.timeout))
        save_test_results(results, workdir)
    detail = [f"{len(generated)} test file(s) generated"]
    detail += [f"  {item.path}: {', '.join(item.cases)}" for item in generated]
    if results is not None:
        detail.append(
            f"  run: {results.total} test(s), {results.failures} failure(s), {results.errors} error(s)"
        )
    _emit(
        args,
        {
            "tests": [item.to_dict() for item in generated],
            "results": results.to_dict() if results is not None else None,
        },
        detail,
    )
    return EXIT_OK


def _cmd_review(args: argparse.Namespace) -> int:
    """Run the local review and write the Qodo handoff."""
    workdir = _workdir(args)
    ticket = _load_ticket(args)
    review = review_workdir(workdir, ticket_id=ticket.id)
    paths = save_review(review, workdir)
    handoff = workdir / "qodo_handoff.md"
    handoff.write_text(qodo_handoff(review, ticket), encoding="utf-8")
    _emit(
        args,
        {"review": review.to_dict()},
        [review.summary]
        + [f"  [{f.severity}] {f.file}:{f.line} {f.rule} -- {f.message}" for f in review.findings[:20]]
        + [f"  artifacts: {paths[0]}, {paths[1]}, {handoff}"],
    )
    return EXIT_OK


def _cmd_gate(args: argparse.Namespace) -> int:
    """Compute the quality gate verdict."""
    workdir = _workdir(args)
    ticket = _load_ticket(args)
    plan = _load_plan(args)
    review = _try_load_review(args)
    results = load_test_results(workdir)
    changes = _try_load_changes(args)
    verdict = evaluate(ticket, plan, review, results, changes)
    artifact = save_gate(verdict, workdir)
    _emit(
        args,
        {"gate": verdict.to_dict()},
        [f"{verdict.verdict} (score {verdict.score:.2f}/100)"]
        + [
            f"  [{'pass' if check.passed else 'fail'}] {check.name}: {check.detail}"
            for check in verdict.checks
        ]
        + [f"  artifact: {artifact}"],
    )
    return EXIT_OK if verdict.passed else EXIT_GATE_REFUSED


def _cmd_pr(args: argparse.Namespace) -> int:
    """Build the pull request description."""
    workdir = _workdir(args)
    ticket = _load_ticket(args)
    plan = _load_plan(args)
    review = _try_load_review(args)
    results = load_test_results(workdir)
    changes = _try_load_changes(args)
    verdict = _try_load_gate(args)
    draft = build_pull_request(ticket, plan, review, results, verdict, changes)
    artifact = save_pr_description(draft.body, workdir)
    _emit(
        args,
        {"pull_request": draft.to_dict()},
        [draft.title, f"  branch: {draft.branch}", f"  artifact: {artifact} ({len(draft.body)} characters)"],
    )
    return EXIT_OK


def _cmd_resolve(args: argparse.Namespace) -> int:
    """Run the fix / re-test / re-review / re-gate loop."""
    workdir = _workdir(args)
    try:
        state = load_resolve_state(workdir)
    except (ArtifactError, FileNotFoundError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_ERROR
    outcome = resolve_loop(state, workdir, 1, max_attempts=int(args.max_attempts), journal=_journal(args))
    artifact = save_resolve(outcome, workdir)
    _emit(
        args,
        {"resolve": outcome.to_dict()},
        [f"{outcome.attempts_used} attempt(s) used, verdict {outcome.verdict.verdict} (score {outcome.verdict.score:.2f})"]
        + [f"  attempt {a.attempt}: {a.detail}" for a in outcome.attempts]
        + [f"  artifact: {artifact}"],
    )
    return EXIT_OK if outcome.passed else EXIT_GATE_REFUSED


def _cmd_monitor(args: argparse.Namespace) -> int:
    """Run the synthetic monitoring checks."""
    workdir = _workdir(args)
    from ticketforge.monitor import monitor_workdir

    checks = monitor_workdir(workdir, include_pipeline=True, journal=_journal(args))
    failed = [check.name for check in checks if not check.passed]
    _emit(
        args,
        {"checks": [check.to_dict() for check in checks]},
        [f"{len(checks) - len(failed)}/{len(checks)} synthetic check(s) passed"]
        + [f"  [{'pass' if c.passed else 'fail'}] {c.name}: {c.detail}" for c in checks],
    )
    return EXIT_OK if not failed else EXIT_ERROR


def _cmd_run(args: argparse.Namespace) -> int:
    """Run the whole pipeline."""
    workdir = _workdir(args)
    repo = _repo(args, default=DEFAULT_REPO)
    if not Path(repo).is_dir():
        print(f"error: repository directory not found: {repo}", file=sys.stderr)
        return EXIT_ERROR
    report = execute_pipeline(
        args.ticket,
        workdir,
        repo,
        max_attempts=int(args.max_attempts),
        timeout=float(args.timeout),
    )
    exit_names = {EXIT_OK: "ok", EXIT_ERROR: "error", EXIT_USAGE: "usage", EXIT_GATE_REFUSED: "gate_refused"}
    _emit(
        args,
        {"pipeline": report.to_dict()},
        [
            f"ticket {report.ticket_id} -- gate {report.gate_verdict or 'n/a'} "
            f"(score {report.gate_score:.2f}), exit {report.exit_code} ({exit_names.get(report.exit_code, '?')})"
        ]
        + [f"  {step.name:<12} {step.status:<8} {step.duration_s:6.3f}s  {step.detail}" for step in report.steps]
        + [f"  artifacts: {workdir}"],
    )
    return report.exit_code


# --------------------------------------------------------------------------- #
# Artifact loaders shared by the single stage commands
# --------------------------------------------------------------------------- #
def _load_ticket(args: argparse.Namespace) -> Any:
    """Load the ticket from the working directory, or re-parse ``--ticket``."""
    from ticketforge.common import load_ticket
    from ticketforge.intake import load_ticket_artifact

    workdir = _workdir(args)
    target = workdir / "ticket.json"
    if target.exists():
        return load_ticket(target)
    source = getattr(args, "ticket", None)
    if source:
        ticket = resolve_ticket_source(source)
        write_ticket(ticket, workdir)
        return ticket
    print(f"error: no ticket found; run 'intake' first or pass --ticket", file=sys.stderr)
    raise SystemExit(EXIT_USAGE)


def _load_investigation(args: argparse.Namespace, ticket: Any, repo: Path) -> Any:
    """Load the investigation, or compute it on the fly."""
    from ticketforge.investigate import investigation_from_ticket, load_investigation_artifact

    try:
        return load_investigation_artifact(_workdir(args))
    except FileNotFoundError:
        return investigation_from_ticket(ticket, repo)


def _load_plan(args: argparse.Namespace) -> Any:
    """Load ``plan.json`` from the working directory."""
    from ticketforge.plan import load_plan_artifact

    try:
        return load_plan_artifact(_workdir(args))
    except FileNotFoundError as exc:
        print(f"error: {exc}", file=sys.stderr)
        raise SystemExit(EXIT_ERROR) from exc


def _try_load_review(args: argparse.Namespace) -> Any:
    """Load ``review.json``, or ``None`` when it is absent."""
    from ticketforge.review import load_review_artifact

    try:
        return load_review_artifact(_workdir(args))
    except FileNotFoundError:
        return None


def _try_load_changes(args: argparse.Namespace) -> Any:
    """Load ``changes.json``, or ``None`` when it is absent."""
    from ticketforge.implement import load_changes

    try:
        return load_changes(_workdir(args))
    except FileNotFoundError:
        return None


def _try_load_gate(args: argparse.Namespace) -> Any:
    """Load ``gate.json``, or ``None`` when it is absent."""
    from ticketforge.gate import load_gate_artifact

    try:
        return load_gate_artifact(_workdir(args))
    except FileNotFoundError:
        return None


# --------------------------------------------------------------------------- #
# Parser
# --------------------------------------------------------------------------- #
def build_parser() -> argparse.ArgumentParser:
    """Build the TicketForge argument parser."""
    parser = argparse.ArgumentParser(
        prog="ticketforge",
        description="TicketForge: carry a ticket from intake to a merge-ready pull request description.",
        epilog="Exit codes: 0 ok, 1 error, 2 usage, 3 quality gate refused.",
    )
    parser.add_argument("--version", action="version", version=f"ticketforge {__version__}")
    parser.add_argument(
        "--workdir",
        default=DEFAULT_WORKDIR,
        metavar="DIR",
        help=f"artifact directory (default: {DEFAULT_WORKDIR})",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="print a machine readable JSON summary instead of plain text",
    )
    subparsers = parser.add_subparsers(dest="command", required=True, metavar="<command>")

    def add(name: str, help_text: str) -> argparse.ArgumentParser:
        """Add one sub-command with the global options repeated after it."""
        sub = subparsers.add_parser(name, help=help_text, description=help_text)
        sub.add_argument(
            "--workdir",
            default=argparse.SUPPRESS,
            metavar="DIR",
            help=f"artifact directory (default: {DEFAULT_WORKDIR})",
        )
        sub.add_argument(
            "--json",
            action="store_true",
            default=argparse.SUPPRESS,
            help="print a machine readable JSON summary",
        )
        return sub

    intake = add("intake", "Parse a ticket (JSON or Markdown) and write ticket.json")
    intake.add_argument("--ticket", required=True, metavar="SOURCE", help="ticket file path or inline ticket text")
    intake.set_defaults(handler=_cmd_intake)

    inv = add("investigate", "Index a repository and search it with the ticket words")
    inv.add_argument("--ticket", default=None, metavar="SOURCE", help="ticket source (optional)")
    inv.add_argument("--repo", default=None, metavar="DIR", help="repository directory (default: <workdir>/repo)")
    inv.set_defaults(handler=_cmd_investigate)

    plan_parser = add("plan", "Build the numbered implementation plan")
    plan_parser.add_argument("--ticket", default=None, metavar="SOURCE", help="ticket source (optional)")
    plan_parser.add_argument("--repo", default=None, metavar="DIR", help="repository directory (default: <workdir>/repo)")
    plan_parser.set_defaults(handler=_cmd_plan)

    implement = add("implement", "Apply the declarative patches of the plan")
    implement.set_defaults(handler=_cmd_implement)

    testgen = add("testgen", "Generate unittest skeletons from the acceptance criteria")
    testgen.add_argument("--no-run", action="store_true", help="only generate the files, do not run them")
    testgen.add_argument("--timeout", default=120.0, type=float, metavar="SECONDS", help="test run timeout (default: 120)")
    testgen.set_defaults(handler=_cmd_testgen)

    review = add("review", "Run the local rule based review and write the Qodo handoff")
    review.set_defaults(handler=_cmd_review)

    gate = add("gate", "Compute the quality gate verdict")
    gate.set_defaults(handler=_cmd_gate)

    pr = add("pr", "Build the pull request description (pr.md, no network call)")
    pr.set_defaults(handler=_cmd_pr)

    resolve = add("resolve", "Fix, re-test, re-review and re-gate, at most three times")
    resolve.add_argument("--max-attempts", default=3, type=int, metavar="N", help="maximum attempts (default: 3)")
    resolve.set_defaults(handler=_cmd_resolve)

    monitor = add("monitor", "Run the synthetic monitoring checks")
    monitor.set_defaults(handler=_cmd_monitor)

    run = add("run", "Run the whole pipeline, from intake to monitor")
    run.add_argument("--ticket", required=True, metavar="SOURCE", help="ticket file path or inline ticket text")
    run.add_argument("--repo", default=DEFAULT_REPO, metavar="DIR", help=f"repository directory (default: {DEFAULT_REPO})")
    run.add_argument("--max-attempts", default=3, type=int, metavar="N", help="maximum resolve attempts (default: 3)")
    run.add_argument("--timeout", default=120.0, type=float, metavar="SECONDS", help="test run timeout (default: 120)")
    run.set_defaults(handler=_cmd_run)

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Entry point of the command line interface."""
    parser = build_parser()
    args = parser.parse_args(argv)
    handler = getattr(args, "handler", None)
    if handler is None:  # pragma: no cover - argparse enforces a command
        parser.print_help()
        return EXIT_USAGE
    try:
        return int(handler(args))
    except KeyboardInterrupt:  # pragma: no cover - interactive
        print("interrupted", file=sys.stderr)
        return EXIT_ERROR
    except TicketForgeError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_ERROR
    except SystemExit as exc:  # raised by the artifact loaders
        return int(exc.code or EXIT_ERROR)
    except Exception as exc:  # noqa: BLE001 - the CLI never crashes with a traceback
        print(f"unexpected error: {type(exc).__name__}: {exc}", file=sys.stderr)
        return EXIT_ERROR


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())