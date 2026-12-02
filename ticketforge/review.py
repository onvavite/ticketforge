"""Stage 6 -- review: a local, rule based code review.

The reviewer is intentionally conservative and fully deterministic: it only
reports what it can prove from the file content.

* ``compile_error`` (**error**) -- the file does not even compile (`py_compile`);
* ``long_line`` (**warning**) -- a line longer than :data:`MAX_LINE_LENGTH`;
* ``todo_marker`` (**warning**) -- a ``TODO``/``FIXME``/``XXX``/``HACK`` marker;
* ``bare_except`` (**warning**) -- ``except:`` catches everything, including
  ``KeyboardInterrupt`` and ``SystemExit``;
* ``unused_import`` (**warning**) -- an imported name that never appears again;
* ``trailing_whitespace``, ``tab_indent``, ``missing_final_newline`` (**info**).

The module also renders the Markdown handoff Qodo (or any other review agent)
receives, so an external reviewer starts from the same evidence.
"""

from __future__ import annotations

import ast
import py_compile
import re
import tempfile
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Sequence

from ticketforge.common import Journal, Ticket, ensure_dir, utc_now, write_json

#: Longest line the reviewer accepts without a warning.
MAX_LINE_LENGTH: int = 120

#: Files larger than this are skipped (protection against generated blobs).
MAX_FILE_BYTES: int = 1_000_000

SEVERITY_INFO: str = "info"
SEVERITY_WARNING: str = "warning"
SEVERITY_ERROR: str = "error"

SEVERITY_ORDER: dict[str, int] = {SEVERITY_ERROR: 0, SEVERITY_WARNING: 1, SEVERITY_INFO: 2}

_MARKER_RE = re.compile(r"#\s*(?:TODO|FIXME|XXX|HACK)\b")


@dataclass(slots=True)
class Finding:
    """One review finding."""

    rule: str
    severity: str
    file: str
    line: int
    message: str

    def to_dict(self) -> dict[str, Any]:
        """Return a JSON-serialisable representation."""
        return {
            "rule": self.rule,
            "severity": self.severity,
            "file": self.file,
            "line": self.line,
            "message": self.message,
        }

    @classmethod
    def from_dict(cls, data: Any) -> Finding:
        """Rebuild a finding from its JSON representation."""
        return cls(
            rule=str(data.get("rule", "")),
            severity=str(data.get("severity", SEVERITY_INFO)),
            file=str(data.get("file", "")),
            line=int(data.get("line", 0) or 0),
            message=str(data.get("message", "")),
        )


@dataclass(slots=True)
class Review:
    """Stage 6 artifact: the findings and their summary."""

    ticket_id: str
    findings: list[Finding]
    files_scanned: list[str]
    summary: str
    counts: dict[str, int] = field(default_factory=dict)
    created_at: str = ""

    @property
    def errors(self) -> int:
        """Number of error findings."""
        return self.counts.get(SEVERITY_ERROR, 0)

    @property
    def warnings(self) -> int:
        """Number of warning findings."""
        return self.counts.get(SEVERITY_WARNING, 0)

    @property
    def infos(self) -> int:
        """Number of informational findings."""
        return self.counts.get(SEVERITY_INFO, 0)

    def to_dict(self) -> dict[str, Any]:
        """Return a JSON-serialisable representation."""
        return {
            "ticket_id": self.ticket_id,
            "created_at": self.created_at,
            "files_scanned": list(self.files_scanned),
            "counts": dict(self.counts),
            "summary": self.summary,
            "findings": [finding.to_dict() for finding in self.findings],
        }

    @classmethod
    def from_dict(cls, data: Any) -> Review:
        """Rebuild a review from its JSON representation."""
        return cls(
            ticket_id=str(data.get("ticket_id", "")),
            findings=[Finding.from_dict(item) for item in data.get("findings", [])],
            files_scanned=[str(item) for item in data.get("files_scanned", [])],
            summary=str(data.get("summary", "")),
            counts={str(key): int(value) for key, value in (data.get("counts", {}) or {}).items()},
            created_at=str(data.get("created_at", "")),
        )


def _severity_counts(findings: Sequence[Finding]) -> dict[str, int]:
    """Count findings per severity."""
    counter = Counter(finding.severity for finding in findings)
    return {severity: counter.get(severity, 0) for severity in (SEVERITY_ERROR, SEVERITY_WARNING, SEVERITY_INFO)}


def _compile_check(path: Path, rel: str, findings: list[Finding]) -> None:
    """Compile one file and record an error finding when it fails."""
    with tempfile.TemporaryDirectory(prefix="ticketforge-") as tmp:
        target = Path(tmp) / (path.stem + ".pyc")
        try:
            py_compile.compile(str(path), doraise=True, cfile=str(target))
        except py_compile.PyCompileError as exc:
            findings.append(
                Finding(
                    rule="compile_error",
                    severity=SEVERITY_ERROR,
                    file=rel,
                    line=0,
                    message=str(exc).splitlines()[-1] if str(exc).splitlines() else "the file does not compile",
                )
            )
        except (OSError, ValueError):  # pragma: no cover - defensive
            return


def _unused_imports(source: str) -> list[tuple[int, str]]:
    """Return ``(lineno, name)`` for every imported name never used again.

    A single-physical-line import (``import json``) is ignored when the same line
    holds another use, and ``from __future__ import annotations`` never counts.
    """
    try:
        tree = ast.parse(source)
    except (SyntaxError, ValueError):
        return []
    bound: list[tuple[int, str]] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                name = alias.asname or alias.name.split(".")[0]
                bound.append((node.lineno, name))
        elif isinstance(node, ast.ImportFrom):
            if node.level:  # relative import: keep it, it may re-export
                continue
            for alias in node.names:
                if alias.name == "*":
                    continue
                name = alias.asname or alias.name
                if name != "annotations":
                    bound.append((node.lineno, name))
    lines = source.splitlines()
    results: list[tuple[int, str]] = []
    for lineno, name in bound:
        occurrences = 0
        for index, line in enumerate(lines, start=1):
            if index == lineno:
                continue
            # ``sys.path`` and ``importlib.import_module`` are real uses of the
            # imported name, so only a following identifier character disqualifies.
            occurrences += len(re.findall(rf"(?<![\w.]){re.escape(name)}(?![\w])", line))
        if occurrences == 0:
            results.append((lineno, name))
    return results


def review_source(path: Path, rel: str) -> list[Finding]:
    """Review one Python source file and return its findings."""
    findings: list[Finding] = []
    try:
        raw = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:  # pragma: no cover - defensive
        return [
            Finding(
                rule="unreadable_file",
                severity=SEVERITY_ERROR,
                file=rel,
                line=0,
                message=str(exc),
            )
        ]
    if len(raw.encode("utf-8")) > MAX_FILE_BYTES:
        return [
            Finding(
                rule="file_too_large",
                severity=SEVERITY_INFO,
                file=rel,
                line=0,
                message=f"skipped: larger than {MAX_FILE_BYTES} bytes",
            )
        ]
    _compile_check(path, rel, findings)
    lines = raw.splitlines()
    for number, line in enumerate(lines, start=1):
        if len(line) > MAX_LINE_LENGTH:
            findings.append(
                Finding(
                    rule="long_line",
                    severity=SEVERITY_WARNING,
                    file=rel,
                    line=number,
                    message=f"line is {len(line)} characters long (limit {MAX_LINE_LENGTH})",
                )
            )
        marker = _MARKER_RE.search(line)
        if marker:
            findings.append(
                Finding(
                    rule="todo_marker",
                    severity=SEVERITY_WARNING,
                    file=rel,
                    line=number,
                    message=f"unresolved marker {marker.group(0).strip()}",
                )
            )
        if re.search(r"except\s*:", line):
            findings.append(
                Finding(
                    rule="bare_except",
                    severity=SEVERITY_WARNING,
                    file=rel,
                    line=number,
                    message="bare 'except:' also catches KeyboardInterrupt and SystemExit",
                )
            )
        if line.rstrip() != line:
            findings.append(
                Finding(
                    rule="trailing_whitespace",
                    severity=SEVERITY_INFO,
                    file=rel,
                    line=number,
                    message="trailing whitespace",
                )
            )
        if "\t" in line[: len(line) - len(line.lstrip())]:
            findings.append(
                Finding(
                    rule="tab_indent",
                    severity=SEVERITY_INFO,
                    file=rel,
                    line=number,
                    message="tab used for indentation",
                )
            )
    if raw and not raw.endswith("\n"):
        findings.append(
            Finding(
                rule="missing_final_newline",
                severity=SEVERITY_INFO,
                file=rel,
                line=len(lines),
                message="file does not end with a newline",
            )
        )
    for lineno, name in _unused_imports(raw):
        findings.append(
            Finding(
                rule="unused_import",
                severity=SEVERITY_WARNING,
                file=rel,
                line=lineno,
                message=f"imported name {name!r} is never used",
            )
        )
    return findings


def review_paths(files: Sequence[Path], root: Path) -> tuple[list[Finding], list[str]]:
    """Review every file of ``files``, reporting paths relative to ``root``."""
    findings: list[Finding] = []
    scanned: list[str] = []
    for path in sorted(files):
        if not path.is_file():
            continue
        rel = path.relative_to(root).as_posix() if path.is_relative_to(root) else path.name
        scanned.append(rel)
        findings.extend(review_source(path, rel))
    findings.sort(key=lambda finding: (SEVERITY_ORDER.get(finding.severity, 9), finding.file, finding.line, finding.rule))
    return findings, scanned


def collect_python_files(roots: Iterable[Path]) -> list[Path]:
    """Return every ``*.py`` file below ``roots``, skipping caches."""
    blocked = {"__pycache__", ".git", ".venv"}
    collected: list[Path] = []
    for root in roots:
        base = Path(root)
        if not base.is_dir():
            continue
        for path in sorted(base.rglob("*.py")):
            if path.is_file() and not any(part in blocked for part in path.parts):
                collected.append(path)
    return collected


def review_workdir(workdir: Path, *, subdirs: Sequence[str] = ("repo", "tests"), ticket_id: str = "") -> Review:
    """Review the sandbox and the generated tests of one working directory."""
    workdir = Path(workdir)
    files = collect_python_files([workdir / sub for sub in subdirs])
    findings, scanned = review_paths(files, workdir)
    counts = _severity_counts(findings)
    summary = (
        f"{len(scanned)} file(s) scanned, {counts.get(SEVERITY_ERROR, 0)} error, "
        f"{counts.get(SEVERITY_WARNING, 0)} warning, {counts.get(SEVERITY_INFO, 0)} info finding(s)"
    )
    return Review(
        ticket_id=ticket_id,
        findings=findings,
        files_scanned=scanned,
        summary=summary,
        counts=counts,
        created_at=utc_now(),
    )


def review_markdown(review: Review) -> str:
    """Render the review as a Markdown report."""
    lines: list[str] = [
        "# Local code review",
        "",
        f"- Ticket: `{review.ticket_id or 'n/a'}`",
        f"- Generated: {review.created_at}",
        "",
        review.summary,
        "",
    ]
    if not review.findings:
        lines.extend(["No finding: every rule passed.", ""])
        return "\n".join(lines)
    lines.extend(
        [
            "| Severity | Rule | File | Line | Message |",
            "| --- | --- | --- | --- | --- |",
        ]
    )
    for finding in review.findings:
        lines.append(
            f"| {finding.severity} | `{finding.rule}` | `{finding.file}` | {finding.line} | {finding.message} |"
        )
    lines.append("")
    return "\n".join(lines)


def save_review(review: Review, workdir: Path) -> tuple[Path, Path]:
    """Write ``review.json`` and ``review.md`` into ``workdir``."""
    base = ensure_dir(Path(workdir))
    json_path = write_json(base / "review.json", review.to_dict())
    md_path = base / "review.md"
    md_path.write_text(review_markdown(review), encoding="utf-8")
    return json_path, md_path


def load_review_artifact(workdir: Path) -> Review:
    """Load a previously saved ``review.json``."""
    from ticketforge.common import read_json

    target = Path(workdir) / "review.json"
    if not target.exists():
        raise FileNotFoundError(f"missing artifact {target}: run the review stage first")
    return Review.from_dict(read_json(target))


def qodo_handoff(review: Review, ticket: Ticket) -> str:
    """Render a structured Markdown handoff for the Qodo review agent.

    The handoff is deliberately self-contained: an external reviewer does not
    need the working directory to know what to look at and why.
    """
    lines: list[str] = [
        "# Review handoff -- Qodo",
        "",
        "## Ticket",
        "",
        f"- Id: `{ticket.id}`",
        f"- Kind: `{ticket.kind}`",
        f"- Priority: `{ticket.priority}`",
        f"- Title: {ticket.title}",
        "",
        "### Description",
        "",
        ticket.body.strip(),
        "",
        "## Local review result",
        "",
        review.summary,
        "",
        f"- errors: **{review.errors}**",
        f"- warnings: **{review.warnings}**",
        f"- info: **{review.infos}**",
        "",
        "## Findings",
        "",
    ]
    if review.findings:
        lines.extend(
            [
                "| Severity | Rule | File | Line | Message |",
                "| --- | --- | --- | --- | --- |",
            ]
        )
        for finding in review.findings[:60]:
            lines.append(
                f"| {finding.severity} | `{finding.rule}` | `{finding.file}` | "
                f"{finding.line} | {finding.message} |"
            )
        if len(review.findings) > 60:
            lines.append(f"| ... | | | | {len(review.findings) - 60} more finding(s) in review.json |")
    else:
        lines.append("No finding from the local rule set.")
    lines.extend(
        [
            "",
            "## Scope reviewed",
            "",
        ]
    )
    lines.extend(f"- `{rel}`" for rel in review.files_scanned or ["(no file scanned)"])
    lines.extend(
        [
            "",
            "## Reviewer focus",
            "",
            "1. Confirm each `warning` is either fixed or justified in the pull request.",
            "2. Confirm no `error` finding remains; the quality gate refuses the change otherwise.",
            "3. Check the generated tests actually assert the acceptance criteria, not only imports.",
            "4. Check the declared patches are limited to the files listed in the plan.",
            "",
            "## Definition of done",
            "",
            "- Every error finding is resolved.",
            "- Every warning is resolved or explicitly justified in the pull request.",
            "- The generated test suite passes locally.",
            "- The quality gate returns PASS.",
            "",
        ]
    )
    return "\n".join(lines)


def review_stage(
    ticket: Ticket,
    workdir: Path,
    *,
    journal: Journal | None = None,
) -> Review:
    """Run the review, persist its artifacts and return the :class:`Review`."""
    review = review_workdir(workdir, ticket_id=ticket.id)
    json_path, md_path = save_review(review, workdir)
    handoff = ensure_dir(Path(workdir)) / "qodo_handoff.md"
    handoff.write_text(qodo_handoff(review, ticket), encoding="utf-8")
    if journal is not None:
        journal.log(
            "review",
            ticket_id=ticket.id,
            errors=review.errors,
            warnings=review.warnings,
            infos=review.infos,
            artifacts=[str(json_path), str(md_path), str(handoff)],
        )
    return review