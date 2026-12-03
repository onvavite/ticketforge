"""`ticketforge gate` — quality gate verdict.

Pass requires ALL of:
- no valid High/Medium finding open in the review,
- tests passing,
- coverage >= 0.80.

Exit 0 when the gate passes, 3 when it refuses.

Modes (all write ``gate-verdict.json``):
- ``gate --review <review.json> --tests-pass <true|false> --coverage <float>``
  (contract mode — verdict from the given evidence)
- ``gate --pr <number>`` (recompute the gate for a PR: fetch the PR via
  ``gh api``, verify the checkout is the PR head, review the PR checkout —
  files/lines changed vs the PR base — run its tests, measure coverage)
- ``gate --run <run-id>`` (recompute from ``evidence/runs/<run-id>/``)
"""

from __future__ import annotations

import os
import re
import sys
from pathlib import Path

from .common import (
    EXIT_GATE_REFUSED,
    TicketForgeError,
    UsageError,
    read_json,
    run_cmd,
    write_json,
)
from .pr import gh_api, parse_github_remote

COVERAGE_THRESHOLD = 0.80


def cmd_gate(review_path: str, tests_pass: bool, coverage: float,
             out_path: str | None = None) -> dict:
    review = read_json(Path(review_path))
    summary = review.get("summary", {})
    open_high_medium = summary.get(
        "open_valid_high_medium",
        sum(1 for f in review.get("findings", [])
            if f.get("valid") and f.get("severity") in ("High", "Medium")),
    )
    checks = {
        "no_open_valid_high_medium": open_high_medium == 0,
        "tests_pass": bool(tests_pass),
        "coverage_at_least_0.80": coverage >= COVERAGE_THRESHOLD,
    }
    passed = all(checks.values())
    verdict = {
        "pass": passed,
        "ticket": review.get("ticket"),
        "checks": checks,
        "open_valid_high_medium": open_high_medium,
        "tests_pass": bool(tests_pass),
        "coverage": coverage,
        "coverage_threshold": COVERAGE_THRESHOLD,
        "reason": (
            "all checks passed"
            if passed
            else "; ".join(k for k, v in checks.items() if not v)
        ),
    }
    dest = Path(out_path) if out_path else Path("gate-verdict.json")
    dest.parent.mkdir(parents=True, exist_ok=True)
    write_json(dest, verdict)
    return {"verdict": verdict, "gate_verdict": str(dest)}


def _parse_bool(value: str) -> bool:
    if value.lower() in ("true", "1", "yes"):
        return True
    if value.lower() in ("false", "0", "no"):
        return False
    raise UsageError(f"gate: --tests-pass must be true|false, got {value!r}")


def _ticket_from_pr(pr: dict, number: int) -> dict:
    title = pr.get("title", "")
    body = pr.get("body", "") or ""
    m = re.match(r"\s*([A-Za-z0-9][A-Za-z0-9._-]*)\s*:", title)
    ticket_id = m.group(1) if m else f"PR-{number}"
    criteria = [line[6:].strip() for line in body.splitlines()
                if line.strip().startswith("- [ ]")]
    return {
        "id": ticket_id,
        "title": title,
        "source": pr.get("html_url", f"PR #{number}"),
        "acceptance_criteria": criteria or ["PR checks green"],
        "body": body,
    }


def _local_head(repo_path: Path) -> str:
    """HEAD of the checkout under review, or '' when it cannot be read."""
    proc = run_cmd(["git", "-C", str(repo_path), "rev-parse", "HEAD"], timeout=30)
    if proc.returncode != 0:
        return ""
    return proc.stdout.strip()


def cmd_gate_pr(number: int, repo: str = ".", out_path: str | None = None) -> dict:
    """Recompute the gate for a PR number from the current checkout."""
    from .review import cmd_review, measure_coverage
    from .run import _run_target_tests

    repo_path = Path(repo)
    if not repo_path.is_dir():
        raise UsageError(f"gate: repo not found: {repo}")
    gh_repo = os.environ.get("GITHUB_REPOSITORY")
    if gh_repo and "/" in gh_repo:
        owner, name = gh_repo.split("/", 1)
    else:
        owner, name = parse_github_remote(repo_path)
    try:
        pr = gh_api("GET", f"repos/{owner}/{name}/pulls/{number}")
    except TicketForgeError as exc:
        raise UsageError(f"gate: cannot fetch PR #{number} from {owner}/{name}: {exc}")
    # The PR is only gateable when the checkout IS the PR head: otherwise
    # the base...HEAD diff is empty (run from the base branch) or reviews
    # unrelated code, and the verdict says nothing about the PR.
    head_sha = (pr.get("head") or {}).get("sha", "")
    local_head = _local_head(repo_path)
    if not head_sha:
        raise UsageError(
            f"gate: PR #{number} has no head sha — cannot verify what is being "
            f"reviewed (checkout is {local_head or 'not a git repository'})")
    if not local_head:
        raise UsageError(
            f"gate: cannot read the HEAD of {repo_path} — checkout the PR head "
            f"{head_sha} and re-run")
    if local_head != head_sha:
        raise UsageError(
            f"gate: PR #{number} head {head_sha} does not match this checkout's "
            f"HEAD {local_head} — check out the PR branch (git fetch origin "
            f"pull/{number}/head && git checkout FETCH_HEAD) and re-run")
    ticket = _ticket_from_pr(pr, number)
    base_sha = (pr.get("base") or {}).get("sha")
    ticket_path = repo_path / ".ticketforge-pr-ticket.json"
    write_json(ticket_path, ticket)
    try:
        review_path = repo_path / ".ticketforge-pr-review.json"
        cmd_review(str(repo_path), str(ticket_path), str(review_path), base=base_sha)
        tests_pass, _ = _run_target_tests(repo_path)
        coverage, _ = measure_coverage(repo_path)
        result = cmd_gate(str(review_path), tests_pass, coverage, out_path)
    finally:
        ticket_path.unlink(missing_ok=True)
    result["verdict"]["pr"] = number
    result["verdict"]["pr_url"] = pr.get("html_url", "")
    dest = Path(result["gate_verdict"])
    write_json(dest, result["verdict"])
    return result


def cmd_gate_run(run_id: str, out_path: str | None = None) -> dict:
    """Recompute the gate from a stored run's evidence."""
    candidates = [Path("evidence") / "runs" / run_id, Path("runs") / run_id]
    run_dir = next((d for d in candidates if d.is_dir()), None)
    if run_dir is None:
        raise UsageError(f"gate: run not found: {run_id} (looked in evidence/runs/ and runs/)")
    review_path = run_dir / "review.json"
    if not review_path.is_file():
        raise UsageError(f"gate: {run_dir} has no review.json")
    manifest = {}
    manifest_path = run_dir / "run.json"
    if manifest_path.is_file():
        manifest = read_json(manifest_path)
    tests_pass = bool(manifest.get("tests_pass", False))
    coverage = float(manifest.get("coverage", 0.0))
    return cmd_gate(str(review_path), tests_pass, coverage, out_path)


def main(argv: list[str]) -> int:
    import argparse

    p = argparse.ArgumentParser(prog="ticketforge gate")
    p.add_argument("--review", default=None)
    p.add_argument("--tests-pass", default=None)
    p.add_argument("--coverage", default=None, type=float)
    p.add_argument("--pr", default=None, type=int,
                   help="recompute the gate for a PR number (CI mode)")
    p.add_argument("--run", default=None, dest="run_id",
                   help="recompute the gate from evidence/runs/<run-id>/")
    p.add_argument("--repo", default=".")
    p.add_argument("--out", default=None)
    args = p.parse_args(argv)
    try:
        if args.pr is not None:
            result = cmd_gate_pr(args.pr, args.repo, args.out)
        elif args.run_id is not None:
            result = cmd_gate_run(args.run_id, args.out)
        elif args.review and args.tests_pass is not None and args.coverage is not None:
            result = cmd_gate(args.review, _parse_bool(args.tests_pass), args.coverage, args.out)
        else:
            p.print_usage(sys.stderr)
            print("gate: need --review + --tests-pass + --coverage, or --pr N, or --run <run-id>",
                  file=sys.stderr)
            return 2
    except UsageError as exc:
        print(f"gate: {exc}", file=sys.stderr)
        return 2
    except TicketForgeError as exc:
        print(f"gate: {exc}", file=sys.stderr)
        return 1
    v = result["verdict"]
    print(f"gate: {'PASS' if v['pass'] else 'REFUSED'} — {v['reason']}")
    print(f"gate: wrote {result['gate_verdict']}")
    return 0 if v["pass"] else EXIT_GATE_REFUSED
