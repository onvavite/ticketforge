"""`ticketforge run` — full end-to-end pipeline for one ticket.

Steps: intake -> investigate -> plan -> implement -> testgen -> run tests
(and measure coverage) -> review -> resolve -> gate -> monitor.
Optionally (--create-pr) opens a real PR via `gh api`.

Ticket input: a ticket Markdown path (contract) or a GitHub issue number
(``--ticket 42`` — fetched via ``gh api`` and converted to a ticket).
``--dry-run`` stops after intake + investigate + plan (no writes to target).

Artifacts land in ``evidence/runs/<ticket-id>-<stamp>/`` (scaffold layout):
``ticket.json`` + ``intake.json``, ``investigation.md`` + ``investigation.json``,
``plan.md``, ``diffstat.txt``, ``tests.xml``, ``review.json``,
``resolution.md``, ``gate-verdict.json`` + ``gate.json``, ``monitor-report.json``,
``run.json`` (manifest), ``run-report.md``.

Exit codes: 0 success, 2 invalid ticket, 3 gate refused, 1 other failure.
"""

from __future__ import annotations

import re
import shutil
import sys
import tempfile
import xml.etree.ElementTree as ET
from datetime import datetime
from pathlib import Path

from .common import EXIT_GATE_REFUSED, TicketForgeError, UsageError, run_cmd, write_json
from .gate import cmd_gate
from .implement import cmd_implement
from .intake import cmd_intake
from .investigate import cmd_investigate
from .monitor import cmd_monitor
from .plan import cmd_plan
from .pr import cmd_pr, gh_api, parse_github_remote
from .resolve import cmd_resolve
from .review import cmd_review, measure_coverage
from .testgen import cmd_testgen


def _run_target_tests(target: Path) -> tuple[bool, str]:
    if not (target / "tests").is_dir():
        return True, "no tests directory"
    proc = run_cmd([sys.executable, "-m", "unittest", "discover", "-s", "tests", "-t", "."],
                   cwd=target, timeout=300)
    tail = (proc.stderr or proc.stdout).strip().splitlines()
    return proc.returncode == 0, tail[-1] if tail else ""


def _junit_xml(target: Path, dest: Path) -> dict:
    """Run the target tests verbosely and write a minimal JUnit XML report."""
    result = {"tests": 0, "failures": 0, "errors": 0}
    if not (target / "tests").is_dir():
        ET.ElementTree(ET.Element("testsuites")).write(dest, encoding="utf-8", xml_declaration=True)
        return result
    proc = run_cmd([sys.executable, "-m", "unittest", "discover", "-s", "tests", "-v", "-t", "."],
                   cwd=target, timeout=300)
    suite = ET.Element("testsuite", {"name": "ticketforge-target-tests"})
    for line in (proc.stderr or "").splitlines():
        m = re.match(r"^(test_\S+) \((\S+)\) \.\.\. (ok|FAIL|ERROR)", line)
        if not m:
            continue
        name, classname, status = m.groups()
        case = ET.SubElement(suite, "testcase", {"name": name, "classname": classname})
        result["tests"] += 1
        if status == "FAIL":
            result["failures"] += 1
            ET.SubElement(case, "failure", {"message": "test failed"})
        elif status == "ERROR":
            result["errors"] += 1
            ET.SubElement(case, "error", {"message": "test error"})
    suite.set("tests", str(result["tests"]))
    suite.set("failures", str(result["failures"]))
    suite.set("errors", str(result["errors"]))
    root = ET.Element("testsuites")
    root.append(suite)
    ET.ElementTree(root).write(dest, encoding="utf-8", xml_declaration=True)
    return result


def _branch_name(ticket: dict) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", ticket["title"].lower()).strip("-")
    slug = "-".join(slug.split("-")[:6])
    tid = re.sub(r"^tf-", "", ticket["id"].lower())
    return f"tf-{tid}-{slug}" if slug else f"tf-{tid}"


def _ticket_from_issue(number: int, target: Path) -> Path:
    """Fetch a GitHub issue via `gh api` and convert it to a ticket Markdown file."""
    import os

    gh_repo = os.environ.get("GITHUB_REPOSITORY")
    if gh_repo and "/" in gh_repo:
        owner, name = gh_repo.split("/", 1)
    else:
        owner, name = parse_github_remote(target)
    try:
        issue = gh_api("GET", f"repos/{owner}/{name}/issues/{number}")
    except TicketForgeError as exc:
        raise UsageError(f"run: cannot fetch issue #{number} from {owner}/{name}: {exc}")
    title = issue.get("title", f"Issue #{number}")
    body = issue.get("body", "") or ""
    criteria = [line[6:].strip() for line in body.splitlines()
                if line.strip().startswith("- [ ]")]
    if not criteria:
        criteria = ["Acceptance criteria from the issue are testable and covered by tests"]
    md = (
        f"---\n"
        f"id: TF-{number}\n"
        f"title: {title}\n"
        f"change_type: {('add-cli-flag' if '--' in body else 'add-function')}\n"
        f"acceptance_criteria:\n"
        + "".join(f'  - "{c}"\n' for c in criteria)
        + f"---\n\n{body}\n"
    )
    tmp = Path(tempfile.mkdtemp(prefix="tf-issue-")) / f"issue-{number}.md"
    tmp.write_text(md, encoding="utf-8")
    return tmp


def _resolve_ticket(ticket_arg: str, target: Path) -> Path:
    if ticket_arg.isdigit():
        return _ticket_from_issue(int(ticket_arg), target)
    path = Path(ticket_arg)
    if not path.is_file():
        raise UsageError(f"run: ticket not found: {ticket_arg}")
    return path


def cmd_run(ticket_md: str, target: str, out_dir: str | None = None,
            create_pr: bool = False, dry_run: bool = False) -> dict:
    ticket_path = _resolve_ticket(ticket_md, Path(target))
    target_dir = Path(target)
    if not target_dir.is_dir():
        raise UsageError(f"run: target not found: {target}")
    # intake first (validates the ticket) so we know the id for the run dir
    tmp = Path(tempfile.mkdtemp(prefix="tf-intake-"))
    try:
        first = cmd_intake(str(ticket_path), str(tmp))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    ticket = first["ticket"]
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    run_id = f"{ticket['id']}-{stamp}"
    run_dir = Path(out_dir) if out_dir else Path("evidence") / "runs" / run_id
    run_dir.mkdir(parents=True, exist_ok=True)
    log: list[str] = [f"# Run — {ticket['id']}: {ticket['title']}", "",
                      f"Started: {stamp}", f"Target: `{target_dir}`", ""]
    steps: dict[str, str] = {}
    verdict = {"pass": False}
    pr_url = None
    pr_number = None
    tests_pass = False
    coverage = 0.0

    def note(name: str, value: str) -> None:
        steps[name] = value
        log.append(f"- {name}: {value}")

    def write_manifest() -> None:
        ticket_number = None
        m = re.match(r"^TF-(\d+)$", ticket["id"])
        if m:
            ticket_number = int(m.group(1))
        write_json(run_dir / "run.json", {
            "run_id": run_id,
            "ticket": ticket["id"],
            "ticket_number": ticket_number,
            "branch": _branch_name(ticket),
            "stages": steps,
            "gate": ("PASS" if verdict.get("pass") else
                     ("FAIL" if steps.get("gate") else None)),
            "pr": pr_number,
            "tests_pass": tests_pass,
            "coverage": round(coverage, 4),
        })

    try:
        r = cmd_intake(str(ticket_path), str(run_dir))
        ticket_json = r["ticket_json"]
        shutil.copy(ticket_json, run_dir / "intake.json")
        note("intake", ticket_json)
        r = cmd_investigate(ticket_json, str(target_dir), str(run_dir / "investigation.md"))
        note("investigate", f"{len(r['ranked'])} relevant file(s)")
        r = cmd_plan(ticket_json, str(run_dir / "investigation.md"), str(run_dir / "plan.md"))
        note("plan", f"{len(r['steps'])} step(s), target `{r['target_file']}`")
        if dry_run:
            note("dry_run", "stopped after plan — no writes to target")
            write_manifest()
            (run_dir / "run-report.md").write_text("\n".join(log) + "\n", encoding="utf-8")
            return {"run_dir": str(run_dir), "steps": steps, "gate_pass": None,
                    "pr_url": None, "ticket": ticket, "dry_run": True}
        r = cmd_implement(ticket_json, str(run_dir / "plan.md"), str(target_dir))
        note("implement", f"{r['change_type']} on {r['file']}")
        (run_dir / "diffstat.txt").write_text(r["diff_stat"] + "\n", encoding="utf-8")
        log.append("```")
        log.append(r["diff_stat"])
        log.append("```")
        r = cmd_testgen(ticket_json, str(target_dir))
        note("testgen", r["test_file"])
        tests_pass, tests_tail = _run_target_tests(target_dir)
        note("tests", f"pass={tests_pass} ({tests_tail})")
        _junit_xml(target_dir, run_dir / "tests.xml")
        coverage, _ = measure_coverage(target_dir)
        note("coverage", f"{coverage:.2f}")
        r = cmd_review(str(target_dir), ticket_json, str(run_dir / "review.json"))
        s = r["report"]["summary"]
        note("review", f"{s['high']} High, {s['medium']} Medium, {s['low']} Low")
        r = cmd_resolve(str(run_dir / "review.json"), str(target_dir),
                        str(run_dir / "resolution.md"))
        note("resolve", f"{r['fixed']} fixed, {r['remaining']} remaining")
        # re-run tests after resolution fixes (resolver may have edited code)
        tests_pass, tests_tail = _run_target_tests(target_dir)
        coverage, _ = measure_coverage(target_dir)
        note("tests_after_resolve", f"pass={tests_pass} ({tests_tail})")
        note("coverage_after_resolve", f"{coverage:.2f}")
        r = cmd_gate(str(run_dir / "review.json"), tests_pass, coverage,
                     str(run_dir / "gate-verdict.json"))
        verdict = r["verdict"]
        shutil.copy(run_dir / "gate-verdict.json", run_dir / "gate.json")
        note("gate", "PASS" if verdict["pass"] else f"REFUSED ({verdict['reason']})")
        r = cmd_monitor(str(target_dir), str(run_dir / "monitor-report.json"))
        note("monitor", r["report"]["status"])
        if create_pr:
            branch = _branch_name(ticket)
            try:
                r = cmd_pr(ticket_json, branch, str(target_dir))
                pr_url = r["pr_url"]
                pr_number = r["pr_number"]
                note("pr", pr_url)
            except (UsageError, TicketForgeError) as exc:
                note("pr", f"skipped: {exc}")
        else:
            note("pr", "skipped (use --create-pr to open a PR)")
    except (UsageError, TicketForgeError) as exc:
        note("failed", str(exc))
        write_manifest()
        (run_dir / "run-report.md").write_text("\n".join(log) + "\n", encoding="utf-8")
        raise
    log.append("")
    log.append(f"Gate: {'PASS' if verdict['pass'] else 'REFUSED'}")
    if pr_url:
        log.append(f"PR: {pr_url}")
    write_manifest()
    (run_dir / "run-report.md").write_text("\n".join(log) + "\n", encoding="utf-8")
    return {"run_dir": str(run_dir), "steps": steps, "gate_pass": verdict["pass"],
            "pr_url": pr_url, "ticket": ticket}


def main(argv: list[str]) -> int:
    import argparse

    p = argparse.ArgumentParser(prog="ticketforge run")
    p.add_argument("ticket", nargs="?", default=None,
                   help="ticket Markdown file (contract) or GitHub issue number")
    p.add_argument("--ticket", default=None, dest="ticket_opt",
                   help="ticket Markdown file or GitHub issue number")
    p.add_argument("--target", required=True)
    p.add_argument("--out", default=None)
    p.add_argument("--create-pr", action="store_true")
    p.add_argument("--dry-run", action="store_true",
                   help="intake + investigate + plan only, no writes to target")
    args = p.parse_args(argv)
    ticket_arg = args.ticket_opt or args.ticket
    if not ticket_arg:
        p.print_usage(sys.stderr)
        print("run: need a ticket Markdown file or an issue number", file=sys.stderr)
        return 2
    try:
        result = cmd_run(ticket_arg, args.target, args.out, args.create_pr, args.dry_run)
    except UsageError as exc:
        print(f"run: {exc}", file=sys.stderr)
        return 2
    except TicketForgeError as exc:
        print(f"run: {exc}", file=sys.stderr)
        return 1
    if result.get("dry_run"):
        print(f"run: dry-run complete — report in {result['run_dir']}")
        return 0
    print(f"run: gate {'PASS' if result['gate_pass'] else 'REFUSED'} — report in {result['run_dir']}")
    if result["pr_url"]:
        print(f"run: PR {result['pr_url']}")
    return 0 if result["gate_pass"] else EXIT_GATE_REFUSED
