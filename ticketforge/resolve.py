"""`ticketforge resolve` — Review Resolver loop (max 3 attempts).

Fixes valid High/Medium findings, re-reviews after each attempt, and
rewrites the review file in place so `gate` sees the post-fix state.
Only the shapes a resolver can rewrite safely are fixed: a finding whose
location is not a complete simple assignment, or whose marker sits inside
a docstring, is left open for a human instead of being rewritten into
broken source.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

from .common import TicketForgeError, UsageError, read_json, write_json
from .review import docstring_line_numbers, review_target

MAX_ATTEMPTS = 3
# A whole line that is nothing but `name = "literal"` (plus a trailing
# comment). Anything else on the line — a `def`, a call, a comma — makes
# the line part of a larger statement, and rewriting it would corrupt it.
SECRET_LINE_RE = re.compile(
    r"(?P<indent>[ \t]*)(?P<name>[A-Za-z_][A-Za-z0-9_]*)\s*=\s*"
    r"(?P<quote>['\"])(?P<value>[^'\"]{8,})(?P=quote)[ \t]*(?:#[^\n]*)?"
)


def _fix_secret(path: Path, line_no: int) -> bool:
    """Move a hardcoded secret to the environment, when the line is one.

    The reported line must be a complete simple assignment: a parameter
    default, a keyword argument followed by a comma, or a value continued
    on the next line belongs to a larger statement, so replacing the line
    would delete a function header or an argument separator. Those are left
    for a human, not rewritten.
    """
    text = path.read_text(encoding="utf-8")
    lines = text.splitlines()
    if line_no < 1 or line_no > len(lines):
        return False
    m = SECRET_LINE_RE.fullmatch(lines[line_no - 1])
    if not m:
        return False
    var = m.group("name")
    env_name = re.sub(r"(?<!^)(?=[A-Z])", "_", var).upper()
    indent = m.group("indent")
    lines[line_no - 1] = (
        f'{indent}{var} = os.environ.get("{env_name}", "")  '
        f"# TicketForge: secret moved to environment"
    )
    text = "\n".join(lines) + "\n"
    if "import os" not in text:
        text = "import os\n" + text
    path.write_text(text, encoding="utf-8")
    return True


def _fix_todo(path: Path, line_no: int) -> bool:
    """Remove a marker left in a comment line.

    A marker that sits inside a docstring is not a comment: truncating the
    line at its first ``#`` would cut the docstring in half (and a
    single-line docstring would lose its closing quotes), so those lines
    are left for a human.
    """
    text = path.read_text(encoding="utf-8")
    lines = text.splitlines()
    if line_no < 1 or line_no > len(lines):
        return False
    if line_no in docstring_line_numbers(text):
        return False
    line = lines[line_no - 1]
    stripped = line.strip()
    if stripped.startswith("#"):
        del lines[line_no - 1]
    elif "#" in line:
        # The line carries code before the marker: only the marker goes. (A
        # line whose text before the `#` were blank would already have been
        # a comment line above, so there is never an empty line to drop.)
        lines[line_no - 1] = line.split("#", 1)[0].rstrip()
    else:
        return False
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return True


def _attempt_fixes(target: Path, findings: list[dict]) -> tuple[list[dict], list[dict]]:
    fixed, remaining = [], []
    for f in findings:
        if not f["valid"] or f["severity"] not in ("High", "Medium"):
            continue
        path = target / f["file"] if f["file"] else None
        ok = False
        if path is not None and path.is_file():
            if "hardcoded secret" in f["message"]:
                ok = _fix_secret(path, f["line"])
            elif "unresolved marker" in f["message"]:
                ok = _fix_todo(path, f["line"])
        (fixed if ok else remaining).append(f)
    return fixed, remaining


def cmd_resolve(review_path: str, target: str, out_path: str | None = None) -> dict:
    review = read_json(Path(review_path))
    target_dir = Path(target)
    if not target_dir.is_dir():
        raise UsageError(f"resolve: target not found: {target}")
    ticket = review.get("ticket") or {}
    ticket.setdefault("id", "unknown")
    ticket.setdefault("title", "")
    attempts: list[dict] = []
    all_fixed: list[dict] = []
    current = review
    for attempt in range(1, MAX_ATTEMPTS + 1):
        open_findings = [
            f for f in current["findings"]
            if f["valid"] and f["severity"] in ("High", "Medium")
        ]
        if not open_findings:
            break
        fixed, remaining = _attempt_fixes(target_dir, open_findings)
        all_fixed.extend(fixed)
        attempts.append(
            {
                "attempt": attempt,
                "tried": len(open_findings),
                "fixed": len(fixed),
                "remaining_after_attempt": len(remaining),
                "fixed_messages": [f"{f['file']}:{f['line']} {f['message']}" for f in fixed],
                "unfixable": [f"{f['file']}:{f['line']} {f['message']}" for f in remaining],
            }
        )
        # re-review from the fixed tree
        current = review_target(target_dir, {**ticket, "source": ticket.get("source", "ticket.json")})
        if not fixed:
            break
    # rewrite the review file in place: gate reads the post-fix state
    write_json(Path(review_path), current)
    dest = Path(out_path) if out_path else Path("resolution.md")
    dest.parent.mkdir(parents=True, exist_ok=True)
    lines = [f"# Resolution — {ticket.get('id', '')}", ""]
    lines.append(f"Attempts used: {len(attempts)} / {MAX_ATTEMPTS}")
    lines.append(f"Findings fixed: {len(all_fixed)}")
    lines.append(f"Remaining valid High/Medium: {current['summary']['open_valid_high_medium']}")
    lines.append("")
    for a in attempts:
        lines.append(f"## Attempt {a['attempt']}")
        lines.append(f"- tried: {a['tried']}, fixed: {a['fixed']}, remaining: {a['remaining_after_attempt']}")
        for msg in a["fixed_messages"]:
            lines.append(f"- FIXED: {msg}")
        for msg in a["unfixable"]:
            lines.append(f"- UNFIXABLE automatically: {msg} (needs a human)")
        lines.append("")
    if current["summary"]["open_valid_high_medium"]:
        lines.append("## Remaining (blocks the gate)")
        for f in current["findings"]:
            if f["valid"] and f["severity"] in ("High", "Medium"):
                lines.append(f"- [{f['severity']}] {f['file']}:{f['line']} {f['message']}")
    else:
        lines.append("All valid High/Medium findings resolved.")
    dest.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return {
        "resolution": str(dest),
        "attempts": attempts,
        "fixed": len(all_fixed),
        "remaining": current["summary"]["open_valid_high_medium"],
        "review": current,
    }


def main(argv: list[str]) -> int:
    import argparse

    p = argparse.ArgumentParser(prog="ticketforge resolve")
    p.add_argument("--review", required=True)
    p.add_argument("--target", required=True)
    p.add_argument("--out", default=None)
    args = p.parse_args(argv)
    try:
        result = cmd_resolve(args.review, args.target, args.out)
    except (UsageError, TicketForgeError) as exc:
        print(f"resolve: {exc}", file=sys.stderr)
        return 2 if isinstance(exc, UsageError) else 1
    print(f"resolve: {result['fixed']} fixed, {result['remaining']} valid High/Medium remaining "
          f"({len(result['attempts'])} attempt(s))")
    print(f"resolve: wrote {result['resolution']}")
    return 0 if result["remaining"] == 0 else 1
