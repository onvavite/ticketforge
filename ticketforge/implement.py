"""Stage 4 -- implement: apply the declarative patches of a plan.

The factory never guesses where a file should go.  A plan step carries a patch
object and this module only performs three well defined operations:

``create_file``
    Write ``content``; an existing, different file is never overwritten.
``append``
    Append ``content``; appending the very same content twice is a no-op.
``replace``
    Replace the first exact occurrence of ``old`` with ``new``.

Every patch path is interpreted **relative to the repository snapshot** at
``<workdir>/repo`` and must resolve inside the working directory: a path that
escapes it (``../..``, an absolute path, a symlink leaving the sandbox) raises
:class:`PatchPathError`.  Patching TicketForge's own package files is refused as
well, so a plan can never rewrite the factory that is running it.

Every applied change is journaled and returned as a :class:`Change` so the
quality gate can report exactly what was touched.
"""

from __future__ import annotations

import hashlib
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable

from ticketforge.common import Journal, TicketForgeError, ensure_dir, utc_now, write_json
from ticketforge.plan import Plan

#: Files never copied into the working sandbox.
SNAPSHOT_IGNORE = shutil.ignore_patterns("__pycache__", "*.pyc", "*.pyo", ".git", ".venv", ".pytest_cache")

#: Sub-directory of the working directory holding the repository snapshot.
REPO_SUBDIR: str = "repo"

STATUS_APPLIED: str = "applied"
STATUS_SKIPPED: str = "skipped"
STATUS_REJECTED: str = "rejected"
STATUS_FAILED: str = "failed"

_ACTIONS = ("create_file", "append", "replace")


class PatchError(TicketForgeError):
    """Raised when a plan step cannot be applied."""


class PatchPathError(PatchError):
    """Raised when a patch path escapes the working directory."""


@dataclass(slots=True)
class Change:
    """One recorded modification of the sandbox."""

    step_id: str
    action: str
    path: str
    status: str
    detail: str = ""
    lines_before: int = 0
    lines_after: int = 0
    digest: str = ""
    created_at: str = ""

    def to_dict(self) -> dict[str, Any]:
        """Return a JSON-serialisable representation."""
        return {
            "step_id": self.step_id,
            "action": self.action,
            "path": self.path,
            "status": self.status,
            "detail": self.detail,
            "lines_before": self.lines_before,
            "lines_after": self.lines_after,
            "digest": self.digest,
            "created_at": self.created_at,
        }

    @classmethod
    def from_dict(cls, data: Any) -> Change:
        """Rebuild a change from its JSON representation."""
        return cls(
            step_id=str(data.get("step_id", "")),
            action=str(data.get("action", "")),
            path=str(data.get("path", "")),
            status=str(data.get("status", "")),
            detail=str(data.get("detail", "")),
            lines_before=int(data.get("lines_before", 0) or 0),
            lines_after=int(data.get("lines_after", 0) or 0),
            digest=str(data.get("digest", "")),
            created_at=str(data.get("created_at", "")),
        )


def _digest(text: str) -> str:
    """Return a short stable digest of ``text``."""
    return hashlib.sha1(text.encode("utf-8")).hexdigest()[:12]


def snapshot_repo(repo_dir: Path, workdir: Path, *, subdir: str = REPO_SUBDIR, replace: bool = True) -> Path:
    """Copy ``repo_dir`` into ``<workdir>/<subdir>`` and return the copy's path.

    Args:
        repo_dir: Directory to copy.
        workdir: Working directory that owns the sandbox.
        subdir: Name of the sandbox inside the working directory.
        replace: Remove an existing sandbox first, so a run is reproducible.

    Raises:
        PatchError: When ``repo_dir`` does not exist.
    """
    source = Path(repo_dir).expanduser()
    if not source.is_dir():
        raise PatchError(f"repository directory not found: {source}")
    destination = ensure_dir(Path(workdir)) / subdir
    if destination.exists():
        if not replace:
            return destination
        shutil.rmtree(destination)
    ensure_dir(destination.parent)
    shutil.copytree(source, destination, ignore=SNAPSHOT_IGNORE)
    return destination


def resolve_target(workdir: Path, rel_path: str, *, subdir: str = REPO_SUBDIR) -> Path:
    """Resolve a patch path inside the sandbox, refusing any escape.

    Raises:
        PatchPathError: When the path is absolute, contains ``..`` or resolves
            outside the working directory, the sandbox, or the factory package.
    """
    raw = str(rel_path).strip()
    if not raw:
        raise PatchPathError("patch path is empty")
    candidate = Path(raw)
    if candidate.is_absolute() or any(part == ".." for part in candidate.parts):
        raise PatchPathError(f"patch path must be relative to the repository root: {raw}")
    workdir_resolved = Path(workdir).expanduser().resolve()
    sandbox = workdir_resolved / subdir
    target = (sandbox / candidate).resolve()
    for boundary, label in ((workdir_resolved, "working directory"), (sandbox, "repository snapshot")):
        try:
            target.relative_to(boundary)
        except ValueError:
            raise PatchPathError(f"patch path {raw!r} escapes the {label}") from None
    package_root = Path(__file__).resolve().parent
    if target == package_root or package_root in target.parents:
        raise PatchPathError(f"patch path {raw!r} would modify the ticketforge package")
    return target


def _read(path: Path) -> str:
    """Read a text file, returning an empty string when it does not exist."""
    if not path.exists():
        return ""
    return path.read_text(encoding="utf-8")


def _write(path: Path, text: str) -> None:
    """Write ``text`` to ``path``, creating parent directories."""
    ensure_dir(path.parent)
    path.write_text(text, encoding="utf-8")


def _apply_create_file(target: Path, content: str, rel: str) -> Change:
    """Apply a ``create_file`` patch."""
    if target.exists():
        existing = _read(target)
        if existing == content:
            return Change(
                step_id="",
                action="create_file",
                path=rel,
                status=STATUS_SKIPPED,
                detail="file already exists with the same content",
                lines_before=len(existing.splitlines()),
                lines_after=len(existing.splitlines()),
                digest=_digest(existing),
            )
        return Change(
            step_id="",
            action="create_file",
            path=rel,
            status=STATUS_REJECTED,
            detail="refusing to overwrite an existing file with different content",
            lines_before=len(existing.splitlines()),
            lines_after=len(existing.splitlines()),
            digest=_digest(existing),
        )
    _write(target, content)
    return Change(
        step_id="",
        action="create_file",
        path=rel,
        status=STATUS_APPLIED,
        detail=f"created {len(content.splitlines())} line(s)",
        lines_after=len(content.splitlines()),
        digest=_digest(content),
    )


def _apply_append(target: Path, content: str, rel: str) -> Change:
    """Apply an ``append`` patch."""
    existing = _read(target)
    if content in existing:
        return Change(
            step_id="",
            action="append",
            path=rel,
            status=STATUS_SKIPPED,
            detail="content is already present",
            lines_before=len(existing.splitlines()),
            lines_after=len(existing.splitlines()),
            digest=_digest(existing),
        )
    prefix = "" if (not existing or existing.endswith("\n")) else "\n"
    updated = existing + prefix + content
    _write(target, updated)
    return Change(
        step_id="",
        action="append",
        path=rel,
        status=STATUS_APPLIED,
        detail=f"appended {len(content.splitlines())} line(s)",
        lines_before=len(existing.splitlines()),
        lines_after=len(updated.splitlines()),
        digest=_digest(updated),
    )


def _apply_replace(target: Path, old: str, new: str, rel: str) -> Change:
    """Apply a ``replace`` patch on the first exact occurrence of ``old``."""
    existing = _read(target)
    if not target.exists():
        return Change(
            step_id="",
            action="replace",
            path=rel,
            status=STATUS_REJECTED,
            detail="target file does not exist",
        )
    if old not in existing:
        return Change(
            step_id="",
            action="replace",
            path=rel,
            status=STATUS_REJECTED,
            detail="the text to replace was not found (already patched?)",
            lines_before=len(existing.splitlines()),
            lines_after=len(existing.splitlines()),
            digest=_digest(existing),
        )
    if old == new:
        return Change(
            step_id="",
            action="replace",
            path=rel,
            status=STATUS_SKIPPED,
            detail="old and new are identical",
            lines_before=len(existing.splitlines()),
            lines_after=len(existing.splitlines()),
            digest=_digest(existing),
        )
    occurrences = existing.count(old)
    updated = existing.replace(old, new, 1)
    _write(target, updated)
    detail = f"replaced 1 of {occurrences} occurrence(s)"
    return Change(
        step_id="",
        action="replace",
        path=rel,
        status=STATUS_APPLIED,
        detail=detail,
        lines_before=len(existing.splitlines()),
        lines_after=len(updated.splitlines()),
        digest=_digest(updated),
    )


def apply_patch(patch: dict[str, Any], workdir: Path, *, subdir: str = REPO_SUBDIR) -> Change:
    """Apply one declarative patch and return the recorded :class:`Change`."""
    if not isinstance(patch, dict):
        raise PatchError(f"patch must be an object, got {type(patch).__name__}")
    action = str(patch.get("action", "")).strip()
    if action not in _ACTIONS:
        raise PatchError(f"unsupported patch action {action!r}; expected one of {', '.join(_ACTIONS)}")
    rel = str(patch.get("path", "")).strip()
    target = resolve_target(workdir, rel, subdir=subdir)
    if action == "create_file":
        content = str(patch.get("content", ""))
        if not content:
            raise PatchError(f"create_file patch on {rel!r} has no content")
        return _apply_create_file(target, content, rel)
    if action == "append":
        content = str(patch.get("content", ""))
        if not content:
            raise PatchError(f"append patch on {rel!r} has no content")
        return _apply_append(target, content, rel)
    old = str(patch.get("old", ""))
    new = str(patch.get("new"))
    if not old:
        raise PatchError(f"replace patch on {rel!r} has no 'old' text")
    return _apply_replace(target, old, new, rel)


def apply_plan(plan: Plan, workdir: Path, *, subdir: str = REPO_SUBDIR) -> list[Change]:
    """Apply every patch carried by ``plan`` and return the recorded changes.

    Raises:
        PatchError: When the sandbox is missing or a patch is malformed.
        PatchPathError: When a patch path escapes the working directory.
    """
    sandbox = Path(workdir) / subdir
    if not sandbox.is_dir():
        raise PatchError(f"repository snapshot not found: {sandbox}")
    changes: list[Change] = []
    for step in plan.steps:
        patch = step.patch
        if not patch:
            changes.append(
                Change(
                    step_id=step.id,
                    action="manual",
                    path="",
                    status=STATUS_SKIPPED,
                    detail="no declarative patch: the step is left to a human",
                )
            )
            continue
        change = apply_patch(patch, workdir, subdir=subdir)
        change.step_id = step.id
        change.created_at = utc_now()
        changes.append(change)
    return changes


def write_changes(changes: Iterable[Change], workdir: Path) -> Path:
    """Write ``changes.json`` into ``workdir`` and return its path."""
    rows = [change.to_dict() for change in changes]
    payload = {
        "created_at": utc_now(),
        "total": len(rows),
        "applied": sum(1 for row in rows if row["status"] == STATUS_APPLIED),
        "skipped": sum(1 for row in rows if row["status"] == STATUS_SKIPPED),
        "rejected": sum(1 for row in rows if row["status"] == STATUS_REJECTED),
        "failed": sum(1 for row in rows if row["status"] == STATUS_FAILED),
        "changes": rows,
    }
    return write_json(Path(workdir) / "changes.json", payload)


def load_changes(workdir: Path) -> list[Change]:
    """Load a previously saved ``changes.json``."""
    target = Path(workdir) / "changes.json"
    if not target.exists():
        raise FileNotFoundError(f"missing artifact {target}: run the implement stage first")
    from ticketforge.common import read_json

    data = read_json(target)
    return [Change.from_dict(row) for row in data.get("changes", [])]


def implement_plan(
    plan: Plan,
    workdir: Path,
    *,
    subdir: str = REPO_SUBDIR,
    journal: Journal | None = None,
) -> list[Change]:
    """Apply the plan, persist ``changes.json`` and journal the outcome."""
    changes = apply_plan(plan, workdir, subdir=subdir)
    artifact = write_changes(changes, workdir)
    if journal is not None:
        applied = sum(1 for change in changes if change.status == STATUS_APPLIED)
        journal.log(
            "implement",
            ticket_id=plan.ticket_id,
            applied=applied,
            changes=len(changes),
            artifact=str(artifact),
        )
    return changes