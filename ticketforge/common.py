"""Shared primitives for every stage of the TicketForge pipeline.

The whole project only uses the Python standard library, so nothing here ever
imports a third-party package or performs a network call.  This module provides

* the process exit codes used by the CLI (:data:`EXIT_OK` .. :data:`EXIT_GATE_REFUSED`);
* the value objects shared between stages (:class:`Ticket`, :class:`StageResult`);
* typed JSON and JSONL artifact helpers (:func:`read_json`, :func:`write_json`,
  :class:`Journal`);
* the UTC ISO-8601 timestamp helper :func:`utc_now`;
* :func:`run_command`, a thin wrapper around :mod:`subprocess` used by the
  stages that have to execute local processes (test runner, import smoke test).
"""

from __future__ import annotations

import json
import os
import subprocess  # local helper: no shell, no network
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

# --------------------------------------------------------------------------- #
# Exit codes
# --------------------------------------------------------------------------- #
EXIT_OK: int = 0
"""The requested work finished successfully."""

EXIT_ERROR: int = 1
"""An unexpected error stopped the work."""

EXIT_USAGE: int = 2
"""The command line was wrong."""

EXIT_GATE_REFUSED: int = 3
"""The quality gate refused the change, even after the resolve loop."""

EXIT_CODE_LABELS: Mapping[int, str] = {
    EXIT_OK: "ok",
    EXIT_ERROR: "error",
    EXIT_USAGE: "usage",
    EXIT_GATE_REFUSED: "gate_refused",
}

#: Lifecycle statuses a ticket can carry, in pipeline order.
TICKET_STATUSES: tuple[str, ...] = (
    "new",
    "triaged",
    "planned",
    "implemented",
    "tested",
    "reviewed",
    "gated",
    "refused",
    "done",
)

#: Stage statuses used by :class:`StageResult`.
STAGE_OK: str = "ok"
STAGE_SKIPPED: str = "skipped"
STAGE_ERROR: str = "error"
STAGE_REFUSED: str = "refused"


class TicketForgeError(RuntimeError):
    """Base class for every error raised by TicketForge."""


class ArtifactError(TicketForgeError):
    """Raised when a JSON artifact cannot be read or written."""


# --------------------------------------------------------------------------- #
# Value objects
# --------------------------------------------------------------------------- #
@dataclass(slots=True)
class Ticket:
    """A normalised ticket.

    Attributes:
        id: Repository-facing identifier, e.g. ``"001"`` or ``"GH-42"``.
        title: One line summary, never empty.
        body: Full description; at least 20 characters for a valid ticket.
        labels: Repository labels, restricted to bug/feature/docs/chore.
        priority: One of low/medium/high/critical.
        status: Lifecycle status, see :data:`TICKET_STATUSES`.
        source: Where the ticket came from (path, or ``"inline"``).
        created_at: UTC ISO-8601 timestamp of the intake.
    """

    id: str
    title: str
    body: str
    labels: list[str] = field(default_factory=list)
    priority: str = "medium"
    status: str = "new"
    source: str = ""
    created_at: str = ""

    @property
    def kind(self) -> str:
        """Return the ticket's kind: its first recognised label."""
        for label in self.labels:
            if label in ("bug", "feature", "docs", "chore"):
                return label
        return "chore"

    def to_dict(self) -> dict[str, Any]:
        """Return a JSON-serialisable representation."""
        return {
            "id": self.id,
            "title": self.title,
            "body": self.body,
            "labels": list(self.labels),
            "priority": self.priority,
            "status": self.status,
            "source": self.source,
            "created_at": self.created_at,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any], *, source: str = "") -> Ticket:
        """Build a ticket from a mapping without validating it."""
        if not isinstance(data, Mapping):
            raise ArtifactError("ticket payload must be a JSON object")
        labels = data.get("labels", [])
        if isinstance(labels, str):
            labels = [part for part in (chunk.strip() for chunk in labels.split(",")) if part]
        return cls(
            id=str(data.get("id", "")).strip(),
            title=str(data.get("title", "")).strip(),
            body=str(data.get("body", "")),
            labels=[str(label).strip() for label in labels],
            priority=str(data.get("priority", "medium")).strip() or "medium",
            status=str(data.get("status", "new")).strip() or "new",
            source=str(data.get("source", source)),
            created_at=str(data.get("created_at", "")),
        )

    def slug(self) -> str:
        """Return a filesystem/identifier friendly version of the title."""
        cleaned = "".join(char if char.isalnum() else "-" for char in self.title.lower())
        while "--" in cleaned:
            cleaned = cleaned.replace("--", "-")
        return cleaned.strip("-")[:48] or "untitled"


@dataclass(slots=True)
class StageResult:
    """Outcome of one pipeline stage, as recorded in ``pipeline_report.json``."""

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


# --------------------------------------------------------------------------- #
# Time and filesystem helpers
# --------------------------------------------------------------------------- #
def utc_now(*, timespec: str = "seconds") -> str:
    """Return the current UTC time as an ISO-8601 string ending with ``Z``."""
    stamp = datetime.now(timezone.utc).isoformat(timespec=timespec)
    return stamp.replace("+00:00", "Z")


def ensure_dir(path: Path) -> Path:
    """Create ``path`` (and its parents) when missing and return it."""
    directory = Path(path)
    directory.mkdir(parents=True, exist_ok=True)
    return directory


def read_json(path: Path) -> Any:
    """Read a JSON document, raising :class:`ArtifactError` on any problem."""
    target = Path(path)
    try:
        text = target.read_text(encoding="utf-8")
    except OSError as exc:
        raise ArtifactError(f"cannot read {target}: {exc}") from exc
    try:
        return json.loads(text)
    except json.JSONDecodeError as exc:
        raise ArtifactError(f"{target} is not valid JSON: {exc}") from exc


def write_json(path: Path, payload: Any) -> Path:
    """Write ``payload`` as pretty-printed JSON and return the file path."""
    target = Path(path)
    ensure_dir(target.parent)
    try:
        text = json.dumps(payload, indent=2, ensure_ascii=False, default=str)
    except TypeError as exc:
        raise ArtifactError(f"cannot serialise payload for {target}: {exc}") from exc
    try:
        target.write_text(text + "\n", encoding="utf-8")
    except OSError as exc:
        raise ArtifactError(f"cannot write {target}: {exc}") from exc
    return target


def save_ticket(path: Path, ticket: Ticket) -> Path:
    """Persist a ticket as JSON."""
    return write_json(path, ticket.to_dict())


def load_ticket(path: Path) -> Ticket:
    """Load a ticket previously written by :func:`save_ticket`."""
    return Ticket.from_dict(read_json(path), source=str(path))


def write_jsonl(path: Path, rows: Iterable[Mapping[str, Any]]) -> Path:
    """Append ``rows`` to a JSON Lines file and return the file path."""
    target = Path(path)
    ensure_dir(target.parent)
    try:
        with target.open("a", encoding="utf-8") as handle:
            for row in rows:
                handle.write(json.dumps(dict(row), ensure_ascii=False, default=str) + "\n")
    except OSError as exc:
        raise ArtifactError(f"cannot append to {target}: {exc}") from exc
    return target


class Journal:
    """Append-only JSON Lines event log for one working directory."""

    def __init__(self, path: Path) -> None:
        self.path = Path(path)

    def log(self, event: str, **fields: Any) -> None:
        """Append one record with a UTC timestamp and the given fields."""
        record: dict[str, Any] = {"ts": utc_now(), "event": event}
        record.update(fields)
        try:
            ensure_dir(self.path.parent)
            with self.path.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(record, ensure_ascii=False, default=str) + "\n")
        except OSError as exc:  # pragma: no cover - defensive
            raise ArtifactError(f"cannot journal to {self.path}: {exc}") from exc


# --------------------------------------------------------------------------- #
# Local process helper
# --------------------------------------------------------------------------- #
@dataclass(slots=True)
class CommandResult:
    """Result of a locally executed command (never a network call)."""

    argv: Sequence[str]
    returncode: int
    stdout: str
    stderr: str
    duration_s: float
    timed_out: bool = False

    def to_dict(self) -> dict[str, Any]:
        """Return a JSON-serialisable representation."""
        return {
            "argv": [str(item) for item in self.argv],
            "returncode": self.returncode,
            "stdout": self.stdout.splitlines()[-40:],
            "stderr": self.stderr.splitlines()[-40:],
            "duration_s": round(self.duration_s, 4),
            "timed_out": self.timed_out,
        }


def run_command(
    argv: Sequence[str],
    *,
    cwd: Path | None = None,
    timeout: float = 60.0,
    env: Mapping[str, str] | None = None,
) -> CommandResult:
    """Run a local command with a hard timeout and capture its output.

    Args:
        argv: Executable and arguments; no shell is involved.
        cwd: Working directory of the child process.
        timeout: Seconds before the child is killed (:data:`CommandResult.timed_out`
            is then ``True`` and ``returncode`` is ``124``).
        env: Extra environment variables, merged over the current environment.

    Returns:
        A :class:`CommandResult`; the child's exit status is never raised.
    """
    started = time.perf_counter()
    child_env: dict[str, str] | None = None
    if env:
        child_env = dict(os.environ)
        child_env.update({key: str(value) for key, value in env.items()})
    try:
        completed = subprocess.run(  # noqa: S603 - fixed argv, no shell
            [str(item) for item in argv],
            cwd=str(cwd) if cwd is not None else None,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            env=child_env,
        )
    except subprocess.TimeoutExpired as exc:
        stdout = exc.stdout.decode("utf-8", "replace") if isinstance(exc.stdout, bytes) else (exc.stdout or "")
        stderr = exc.stderr.decode("utf-8", "replace") if isinstance(exc.stderr, bytes) else (exc.stderr or "")
        return CommandResult(
            argv=argv,
            returncode=124,
            stdout=stdout,
            stderr=stderr or f"command timed out after {timeout}s",
            duration_s=time.perf_counter() - started,
            timed_out=True,
        )
    except FileNotFoundError as exc:
        return CommandResult(
            argv=argv,
            returncode=127,
            stdout="",
            stderr=str(exc),
            duration_s=time.perf_counter() - started,
        )
    return CommandResult(
        argv=argv,
        returncode=completed.returncode,
        stdout=completed.stdout,
        stderr=completed.stderr,
        duration_s=time.perf_counter() - started,
    )