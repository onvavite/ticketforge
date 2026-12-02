"""Stage 8 -- pr: build the pull request description.

TicketForge never talks to GitHub: no token, no HTTP client, no network call.
It only renders the text a maintainer can paste into a pull request, or a future
call can send, and saves it as ``pr.md``.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Sequence

from ticketforge.common import Journal, Ticket, ensure_dir, utc_now
from ticketforge.gate import PASS_THRESHOLD, GateVerdict
from ticketforge.plan import Plan
from ticketforge.review import Review
from ticketforge.testgen import TestResults

#: Maximum characters of the generated title.
MAX_TITLE_LENGTH: int = 72

#: Conventional-commit prefix used for each ticket kind.
_KIND_PREFIX: dict[str, str] = {
    "bug": "fix",
    "feature": "feat",
    "docs": "docs",
    "chore": "chore",
}


@dataclass(slots=True)
class PullRequestDraft:
    """A pull request description, ready to be pasted."""

    title: str
    body: str
    branch: str
    files: list[str] = field(default_factory=list)
    created_at: str = ""

    def to_dict(self) -> dict[str, Any]:
        """Return a JSON-serialisable representation."""
        return {
            "title": self.title,
            "body": self.body,
            "branch": self.branch,
            "files": list(self.files),
            "created_at": self.created_at,
        }


def pr_title(ticket: Ticket) -> str:
    """Return a conventional-commit style title for the ticket."""
    prefix = _KIND_PREFIX.get(ticket.kind, "chore")
    title = f"{prefix}: {ticket.title}"
    return title[:MAX_TITLE_LENGTH].rstrip()


def pr_branch(ticket: Ticket) -> str:
    """Return the branch name the work would live on."""
    kind = _KIND_PREFIX.get(ticket.kind, "chore")
    return f"{kind}/{ticket.id.lower()}-{ticket.slug()}"[:64]


def build_pr_description(
    ticket: Ticket,
    plan: Plan | None = None,
    review: Review | None = None,
    test_results: TestResults | None = None,
    gate: GateVerdict | None = None,
    changes: Sequence[Any] | None = None,
) -> str:
    """Return the Markdown pull request description.

    Args:
        ticket: The ticket behind the change.
        plan: The implementation plan, rendered step by step.
        review: The local review, rendered as a findings table.
        test_results: The generated suite outcome.
        gate: The computed quality gate verdict.
        changes: The applied changes, rendered as a file list.

    Returns:
        The description, without the title line.
    """
    lines: list[str] = [
        "## Summary",
        "",
        ticket.body.strip() or ticket.title,
        "",
        f"- Ticket: `{ticket.id}` ({ticket.kind}, {ticket.priority} priority)",
        f"- Branch: `{pr_branch(ticket)}`",
        "",
    ]

    if plan is not None and plan.steps:
        lines.extend(["## Plan", ""])
        for step in plan.steps:
            lines.append(f"{step.id}. **{step.title}**")
            files = ", ".join(f"`{rel}`" for rel in step.files) or "no file"
            lines.append(f"   - Files: {files}")
            lines.append(f"   - {step.description}")
            if step.acceptance:
                lines.extend(f"   - Acceptance: {criterion}" for criterion in step.acceptance)
            lines.append("")
    elif plan is not None:
        lines.extend(["## Plan", "", "The plan holds no step.", ""])

    if changes is not None:
        applied = [change for change in changes if str(getattr(change, "status", "")) == "applied"]
        other = [change for change in changes if str(getattr(change, "status", "")) != "applied"]
        lines.extend(["## Changes", ""])
        if applied:
            lines.extend(
                f"- `{change.path}` -- {change.action} ({change.detail})" for change in applied
            )
        else:
            lines.append("- No declarative patch was applied.")
        for change in other:
            lines.append(f"- `{change.path or '-'}` -- {change.status}: {change.detail}")
        lines.append("")

    if test_results is not None:
        lines.extend(
            [
                "## Tests",
                "",
                f"- Generated suite: **{test_results.total}** test(s), "
                f"**{test_results.passed}** passed, **{test_results.failures}** failed, "
                f"**{test_results.errors}** error(s), **{test_results.skipped}** skipped",
            ]
        )
        for name in list(test_results.failed_names) + list(test_results.error_names):
            lines.append(f"- Failing case: `{name}`")
        if test_results.note:
            lines.append(f"- Note: {test_results.note}")
        lines.append("")

    if gate is not None:
        lines.extend(
            [
                "## Quality gate",
                "",
                f"- Verdict: **{gate.verdict}** (score **{gate.score:.2f}/100**, threshold {PASS_THRESHOLD:.0f})",
                "",
                "| Check | Blocking | Result | Detail |",
                "| --- | --- | --- | --- |",
            ]
        )
        for check in gate.checks:
            lines.append(
                f"| `{check.name}` | {'yes' if check.blocking else 'no'} | "
                f"{'pass' if check.passed else 'FAIL'} | {check.detail} |"
            )
        lines.append("")

    if review is not None:
        lines.extend(
            [
                "## Review",
                "",
                review.summary,
                "",
            ]
        )
        if review.findings:
            lines.extend(["| Severity | Rule | File | Line | Message |", "| --- | --- | --- | --- | --- |"])
            for finding in review.findings:
                lines.append(
                    f"| {finding.severity} | `{finding.rule}` | `{finding.file}` | "
                    f"{finding.line} | {finding.message} |"
                )
        else:
            lines.append("No finding from the local rule set.")
        lines.append("")

    lines.extend(
        [
            "## Checklist",
            "",
            "- [ ] The plan steps are implemented and the acceptance criteria are met.",
            "- [ ] The generated tests pass locally (`python -m unittest discover`).",
            "- [ ] No error finding remains, and every warning is fixed or justified.",
            "- [ ] The quality gate returns **PASS**.",
            "- [ ] No file outside the scope of the ticket was touched.",
            "",
            "---",
            "",
            f"Generated by TicketForge on {utc_now()} -- description only, no pull request was created.",
            "",
        ]
    )
    return "\n".join(lines)


def build_pull_request(
    ticket: Ticket,
    plan: Plan | None = None,
    review: Review | None = None,
    test_results: TestResults | None = None,
    gate: GateVerdict | None = None,
    changes: Sequence[Any] | None = None,
) -> PullRequestDraft:
    """Return the full pull request draft (title, body and branch)."""
    files = sorted({str(getattr(change, "path", "")) for change in (changes or []) if getattr(change, "path", "")})
    return PullRequestDraft(
        title=pr_title(ticket),
        body=build_pr_description(ticket, plan, review, test_results, gate, changes),
        branch=pr_branch(ticket),
        files=files,
        created_at=utc_now(),
    )


def save_pr_description(text: str, workdir: Path) -> Path:
    """Write ``pr.md`` into ``workdir`` and return its path."""
    base = ensure_dir(Path(workdir))
    target = base / "pr.md"
    target.write_text(text, encoding="utf-8")
    return target


def write_pull_request(
    ticket: Ticket,
    workdir: Path,
    *,
    plan: Plan | None = None,
    review: Review | None = None,
    test_results: TestResults | None = None,
    gate: GateVerdict | None = None,
    changes: Sequence[Any] | None = None,
    journal: Journal | None = None,
) -> PullRequestDraft:
    """Build the draft, save ``pr.md`` and return the draft."""
    draft = build_pull_request(ticket, plan, review, test_results, gate, changes)
    artifact = save_pr_description(draft.body, workdir)
    if journal is not None:
        journal.log("pr", ticket_id=ticket.id, title=draft.title, artifact=str(artifact))
    return draft