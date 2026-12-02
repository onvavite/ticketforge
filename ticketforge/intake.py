"""Stage 1 -- intake: turn a raw ticket into a normalised :class:`Ticket`.

Two source formats are accepted:

* a JSON document (or an already parsed mapping) with the keys ``id``,
  ``title``, ``body``, ``labels``, ``priority`` and ``status``;
* a Markdown document whose first heading is the title, whose ``Key: value``
  lines carry the metadata and whose remaining text is the body.  A fenced
  ```json block is also accepted inside a Markdown file.

The ticket is validated before it is returned: the title must not be empty, the
body must hold at least :data:`MIN_BODY_CHARS` characters, the labels must come
from :data:`ALLOWED_LABELS` and the priority from :data:`ALLOWED_PRIORITIES`.
"""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any, Mapping, Sequence

from ticketforge.common import (
    ArtifactError,
    Journal,
    Ticket,
    ensure_dir,
    utc_now,
)

#: Labels the factory knows how to act on.
ALLOWED_LABELS: tuple[str, ...] = ("bug", "feature", "docs", "chore")

#: Accepted priorities, ordered from the least to the most urgent.
ALLOWED_PRIORITIES: tuple[str, ...] = ("low", "medium", "high", "critical")

#: Shortest body TicketForge accepts: below that, the ticket is too vague to plan.
MIN_BODY_CHARS: int = 20

#: Metadata keys understood in a Markdown ticket.
METADATA_KEYS: tuple[str, ...] = ("id", "title", "labels", "label", "priority", "status")

_HEADING_RE = re.compile(r"^\s{0,3}#{1,6}\s+(?P<title>\S.*?)\s*$")
_META_RE = re.compile(r"^\s{0,3}(?:[-*+]\s+)?(?:\*\*|__)?(?P<key>[A-Za-z][A-Za-z _-]*?)(?:\*\*|__)?\s*[:=]\s*(?P<value>\S.*?)\s*$")
_JSON_FENCE_RE = re.compile(r"```(?:json)?\s*(?P<payload>\{.*?\})\s*```", re.DOTALL)
_LABEL_SPLIT_RE = re.compile(r"[,\s]+")


class IntakeError(ValueError):
    """Raised when a ticket cannot be parsed or fails validation."""


def _slugify(title: str) -> str:
    """Return a lower-case, hyphen separated version of ``title``."""
    cleaned = re.sub(r"[^0-9a-zA-Z]+", "-", title).strip("-").lower()
    return cleaned[:48] or "untitled"


def _derive_id(title: str) -> str:
    """Derive a deterministic ticket id from the title.

    The digest keeps ids stable across runs while staying short enough for file
    names and pull request titles.
    """
    digest = hashlib.sha1(title.encode("utf-8")).hexdigest()[:6]
    return f"T-{_slugify(title)[:24]}-{digest}"


def _normalise_labels(raw: Any) -> list[str]:
    """Return labels as a de-duplicated list of lower-case strings."""
    if raw is None:
        return []
    if isinstance(raw, str):
        candidates = _LABEL_SPLIT_RE.split(raw)
    elif isinstance(raw, Sequence):
        candidates = [str(item) for item in raw]
    else:
        candidates = [str(raw)]
    labels: list[str] = []
    for candidate in candidates:
        label = candidate.strip().lower()
        if label and label not in labels:
            labels.append(label)
    return labels


def parse_ticket_markdown(text: str) -> dict[str, Any]:
    """Parse a Markdown ticket into the raw ticket mapping."""
    fields: dict[str, Any] = {}
    body_lines: list[str] = []
    title: str | None = None
    in_fence = False

    for line in text.splitlines():
        if line.strip().startswith("```"):
            in_fence = not in_fence
            body_lines.append(line)
            continue
        if in_fence:
            body_lines.append(line)
            continue
        if title is None:
            heading = _HEADING_RE.match(line)
            if heading:
                title = heading.group("title")
                continue
        meta = _META_RE.match(line)
        key = meta.group("key").strip().lower().replace(" ", "_") if meta else ""
        if meta and key in {name.replace("_", "-") for name in METADATA_KEYS} | set(METADATA_KEYS):
            normalised = key.replace("-", "_")
            value = meta.group("value").strip()
            if normalised == "label":
                normalised = "labels"
            fields[normalised] = value
            continue
        if meta and key in ("body", "description"):
            fields["body"] = meta.group("value").strip()
            continue
        body_lines.append(line)

    if title:
        fields["title"] = title
    body = "\n".join(body_lines).strip()
    if body:
        fields["body"] = body
    return fields


def _parse_text(source: str) -> dict[str, Any]:
    """Return the raw ticket mapping found in ``source`` (Markdown or JSON)."""
    text = source.strip()
    if not text:
        raise IntakeError("ticket source is empty")
    if text.startswith("{"):
        try:
            payload = json.loads(text)
        except ValueError as exc:
            raise IntakeError(f"ticket source is not valid JSON: {exc}") from exc
        if not isinstance(payload, Mapping):
            raise IntakeError("ticket JSON must be an object")
        return dict(payload)
    fence = _JSON_FENCE_RE.search(text)
    if fence and not text.lstrip().startswith("#"):
        try:
            payload = json.loads(fence.group("payload"))
        except ValueError as exc:
            raise IntakeError(f"ticket JSON block is not valid JSON: {exc}") from exc
        if isinstance(payload, Mapping):
            return dict(payload)
    return parse_ticket_markdown(source)


def intake_ticket(source: str | Mapping[str, Any]) -> Ticket:
    """Parse and validate ``source`` into a normalised :class:`Ticket`.

    Args:
        source: A JSON string, a Markdown string, or an already parsed mapping.

    Returns:
        The validated ticket; ``created_at`` defaults to now and ``source`` keeps
        ``"inline"`` when nothing better is known.

    Raises:
        IntakeError: When the source cannot be parsed or the ticket is invalid.
    """
    if isinstance(source, Ticket):
        raw: dict[str, Any] = source.to_dict()
    elif isinstance(source, Mapping):
        raw = dict(source)
    elif isinstance(source, str):
        raw = _parse_text(source)
    else:
        raise IntakeError(f"unsupported ticket source type: {type(source).__name__}")

    labels = _normalise_labels(raw.get("labels"))
    title = str(raw.get("title", "")).strip()
    body = str(raw.get("body", "")).strip()
    priority = str(raw.get("priority", "medium")).strip().lower() or "medium"
    ticket_id = str(raw.get("id", "")).strip()
    status = str(raw.get("status", "new")).strip() or "new"

    ticket = Ticket(
        id=ticket_id or _derive_id(title or body[:32]),
        title=title,
        body=body,
        labels=labels,
        priority=priority,
        status=status,
        source="inline",
        created_at=utc_now(),
    )
    problems = validate_ticket(ticket)
    if problems:
        raise IntakeError("invalid ticket: " + "; ".join(problems))
    return ticket


def validate_ticket(ticket: Ticket) -> list[str]:
    """Return the list of validation problems, empty when the ticket is valid."""
    problems: list[str] = []
    if not ticket.title.strip():
        problems.append("title must not be empty")
    if len(ticket.body) < MIN_BODY_CHARS:
        problems.append(f"body must hold at least {MIN_BODY_CHARS} characters, got {len(ticket.body)}")
    if not ticket.labels:
        problems.append(f"at least one label is required (allowed: {', '.join(ALLOWED_LABELS)})")
    unknown = [label for label in ticket.labels if label not in ALLOWED_LABELS]
    if unknown:
        problems.append(f"unknown labels {unknown}; allowed: {', '.join(ALLOWED_LABELS)}")
    if ticket.priority not in ALLOWED_PRIORITIES:
        problems.append(f"unknown priority {ticket.priority!r}; allowed: {', '.join(ALLOWED_PRIORITIES)}")
    return problems


def intake_from_file(path: Path) -> Ticket:
    """Read a ticket file (``.json`` or ``.md``) and normalise it.

    Raises:
        IntakeError: When the file cannot be read or parsed.
    """
    target = Path(path)
    try:
        text = target.read_text(encoding="utf-8")
    except OSError as exc:
        raise IntakeError(f"cannot read ticket file {target}: {exc}") from exc
    ticket = intake_ticket(text)
    ticket.source = str(target)
    if not ticket.id:
        ticket.id = _derive_id(ticket.title)
    return ticket


def write_ticket(ticket: Ticket, workdir: Path, *, journal: Journal | None = None) -> Path:
    """Write ``ticket.json`` into ``workdir`` and return the artifact path."""
    target = ensure_dir(Path(workdir)) / "ticket.json"
    from ticketforge.common import save_ticket

    save_ticket(target, ticket)
    if journal is not None:
        journal.log("intake", ticket_id=ticket.id, kind=ticket.kind, artifact=str(target))
    return target


def load_ticket_artifact(workdir: Path) -> Ticket:
    """Load ``<workdir>/ticket.json``, raising :class:`ArtifactError` if absent."""
    from ticketforge.common import load_ticket

    target = Path(workdir) / "ticket.json"
    if not target.exists():
        raise ArtifactError(f"missing artifact {target}: run the intake stage first")
    return load_ticket(target)