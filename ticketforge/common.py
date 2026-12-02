"""TicketForge — shared helpers (stdlib only)."""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path

EXIT_OK = 0
EXIT_FAIL = 1
EXIT_USAGE = 2
EXIT_GATE_REFUSED = 3


class TicketForgeError(Exception):
    """A failure of a pipeline step (exit 1)."""


class UsageError(Exception):
    """Invalid input / usage (exit 2)."""


def eprint(*args: object) -> None:
    print(*args, file=sys.stderr)


def write_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def read_json(path: Path) -> dict:
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise UsageError(f"file not found: {path}")
    except json.JSONDecodeError as exc:
        raise UsageError(f"invalid JSON in {path}: {exc}")


# ---------------------------------------------------------------- front-matter

def parse_front_matter(text: str) -> tuple[dict, str]:
    """Parse ``---`` YAML-ish front-matter. Returns (meta, body).

    Supports ``key: value`` (plain / single- / double-quoted), lists::

        key:
          - item
          - item

    and block scalars::

        key: |
          line
          line
    """
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        raise UsageError("ticket is missing front-matter (expected '---' on line 1)")
    try:
        end = lines.index("---", 1)
    except ValueError:
        raise UsageError("ticket front-matter is not closed (missing second '---')")
    meta: dict = {}
    i = 1
    while i < end:
        raw = lines[i]
        if not raw.strip() or raw.strip().startswith("#"):
            i += 1
            continue
        m = re.match(r"^([A-Za-z0-9_]+):\s*(.*)$", raw)
        if not m:
            raise UsageError(f"invalid front-matter line {i + 1}: {raw!r}")
        key, value = m.group(1), m.group(2).strip()
        if value == "|":
            block: list[str] = []
            i += 1
            while i < end and (lines[i].startswith((" ", "\t")) or not lines[i].strip()):
                block.append(lines[i])
                i += 1
            # dedent by the smallest indent
            indents = [len(l) - len(l.lstrip()) for l in block if l.strip()]
            pad = min(indents) if indents else 0
            meta[key] = "\n".join(l[pad:] if len(l) >= pad else "" for l in block).rstrip("\n")
            continue
        if value == "":
            items: list[str] = []
            i += 1
            while i < end:
                lm = re.match(r"^\s*-\s+(.*)$", lines[i])
                if not lm:
                    break
                items.append(_unquote(lm.group(1).strip()))
                i += 1
            meta[key] = items
            continue
        meta[key] = _unquote(value)
        i += 1
    body = "\n".join(lines[end + 1 :]).strip() + "\n"
    return meta, body


def _unquote(value: str) -> str:
    if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
        return value[1:-1]
    return value


# ---------------------------------------------------------------- ticket

REQUIRED_TICKET_FIELDS = ("id", "title", "acceptance_criteria")


def load_ticket(path: str | Path) -> dict:
    """Load and validate a ticket JSON file."""
    data = read_json(Path(path))
    _validate_ticket_dict(data, source=str(path))
    return data


def parse_ticket_file(path: str | Path) -> dict:
    """Parse and validate a ticket Markdown file. Returns the ticket dict."""
    text = Path(path).read_text(encoding="utf-8")
    meta, body = parse_front_matter(text)
    ticket = dict(meta)
    ticket["body"] = body
    ticket["source"] = str(path)
    _validate_ticket_dict(ticket, source=str(path))
    return ticket


def _validate_ticket_dict(ticket: dict, source: str) -> None:
    for field in REQUIRED_TICKET_FIELDS:
        if field not in ticket or ticket[field] in (None, "", []):
            raise UsageError(f"invalid ticket ({source}): missing or empty required field '{field}'")
    criteria = ticket["acceptance_criteria"]
    if not isinstance(criteria, list) or not all(isinstance(c, str) and c.strip() for c in criteria):
        raise UsageError(f"invalid ticket ({source}): 'acceptance_criteria' must be a non-empty list of strings")
    if not isinstance(ticket["id"], str) or not re.match(r"^[A-Za-z0-9][A-Za-z0-9._-]*$", ticket["id"]):
        raise UsageError(f"invalid ticket ({source}): 'id' must be a non-empty slug")


# ---------------------------------------------------------------- misc

STOPWORDS = {
    "the", "a", "an", "and", "or", "to", "of", "in", "on", "for", "with", "add",
    "should", "must", "when", "that", "this", "it", "is", "are", "be", "by",
    "as", "at", "from", "into", "via", "using", "use", "new", "le", "la",
}


def keywords_of(ticket: dict) -> list[str]:
    text = " ".join(
        [str(ticket.get("title", "")), str(ticket.get("body", ""))]
        + [str(c) for c in ticket.get("acceptance_criteria", [])]
    )
    words = re.findall(r"[A-Za-z][A-Za-z0-9_]{2,}", text.lower())
    seen: list[str] = []
    for w in words:
        if w not in STOPWORDS and w not in seen:
            seen.append(w)
    return seen


def run_cmd(argv: list[str], cwd: str | Path | None = None, timeout: int = 120) -> subprocess.CompletedProcess:
    return subprocess.run(argv, cwd=str(cwd) if cwd else None, capture_output=True,
                          text=True, timeout=timeout, check=False)


def python_files_under(root: Path) -> list[Path]:
    out: list[Path] = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in {".git", "__pycache__", ".venv", "venv", "node_modules", ".ticketforge"}]
        for name in sorted(filenames):
            if name.endswith(".py"):
                out.append(Path(dirpath) / name)
    return sorted(out)


def unified_diff_stat(before: dict[str, str], after: dict[str, str]) -> tuple[str, list[dict]]:
    """Diff stat between two {relpath: content} snapshots. Returns (text, rows)."""
    import difflib

    rows: list[dict] = []
    total_add = total_del = 0
    for path in sorted(set(before) | set(after)):
        old = before.get(path, "").splitlines()
        new = after.get(path, "").splitlines()
        diff = list(difflib.unified_diff(old, new, lineterm=""))
        added = sum(1 for line in diff if line.startswith("+") and not line.startswith("+++"))
        removed = sum(1 for line in diff if line.startswith("-") and not line.startswith("---"))
        if added or removed or path not in before:
            rows.append({"file": path, "added": added, "removed": removed})
            total_add += added
            total_del += removed
    lines = [f" {r['file']:50s} +{r['added']} -{r['removed']}" for r in rows]
    lines.append(f" {len(rows)} file(s) changed, {total_add} insertion(s)(+), {total_del} deletion(s)(-)")
    return "\n".join(lines), rows
