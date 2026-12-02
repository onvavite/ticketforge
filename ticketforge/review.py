"""`ticketforge review` — rule-based local reviewer + line coverage of changes.

Rules
- secret: a string literal assigned to a secret-looking name -> High, valid.
  A secret-looking name assigned from a call / env lookup -> Low, valid=False
  (needs a human look, not an auto-block).
- TODO/FIXME left in changed code -> Medium, valid.
- style: line > 100 chars, tab indentation, missing trailing newline,
  unused import -> Low, valid.
- coverage: modified lines (git diff) not executed by the target test-suite
  (measured with stdlib ``trace``) -> Medium, valid.

The ticket (id + title + source) is embedded in the report (J12).
"""

from __future__ import annotations

import ast
import re
import sys
import tempfile
from pathlib import Path

from .common import UsageError, load_ticket, run_cmd, write_json

SECRET_NAMES = re.compile(r"(api[_-]?key|password|passwd|secret|private[_-]?key|token)", re.IGNORECASE)
SECRET_ASSIGN = re.compile(
    r"""(?P<name>[A-Za-z_][A-Za-z0-9_]*)\s*=\s*(?P<value>['"][^'"]{8,}['"])"""
)
SECRET_MENTION = re.compile(r"(?P<name>[A-Za-z_][A-Za-z0-9_]*)\s*=\s*(?P<value>[A-Za-z_][\w.]*\()")
TODO_RE = re.compile(r"\b(TODO|FIXME|XXX|HACK)\b")
MAX_LINE_LENGTH = 100


def git_changed_files(target: Path) -> list[Path]:
    proc = run_cmd(["git", "-C", str(target), "diff", "--name-only", "HEAD"], timeout=60)
    if proc.returncode != 0:
        proc = run_cmd(["git", "-C", str(target), "status", "--porcelain"], timeout=60)
        if proc.returncode != 0:
            return []
        files = []
        for line in proc.stdout.splitlines():
            path = line[3:].strip().strip('"')
            files.append(target / path)
        return [f for f in files if f.suffix == ".py" and f.is_file()]
    return [target / line.strip() for line in proc.stdout.splitlines() if line.strip().endswith(".py")]


def git_modified_lines(target: Path) -> dict[str, set[int]]:
    """{relpath: set of new-file line numbers} from `git diff -U0`."""
    proc = run_cmd(["git", "-C", str(target), "diff", "-U0", "--", "*.py"], timeout=60)
    out: dict[str, set[int]] = {}
    current: str | None = None
    new_line = 0
    for line in proc.stdout.splitlines():
        if line.startswith("+++ b/"):
            current = line[6:]
            out.setdefault(current, set())
        elif line.startswith("@@ "):
            m = re.match(r"@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@", line)
            if m:
                new_line = int(m.group(1))
        elif current is not None:
            if line.startswith("+") and not line.startswith("+++"):
                out[current].add(new_line)
                new_line += 1
            elif line.startswith("-") and not line.startswith("---"):
                pass
            else:
                new_line += 1
    return out


def measure_coverage(target: Path) -> tuple[float, dict[str, set[int]]]:
    """Run the target tests under stdlib ``trace``; return (ratio, missed lines).

    missed lines: {relpath: set of line numbers never executed}.
    Only modules that are files of the target itself (outside ``tests/``)
    count — the stdlib / unittest modules traced along the way are ignored.
    Note the tests must exercise the code in-process (import + call) for a
    line to count: subprocess-based CLI tests cannot be traced by the parent.
    """
    tests_dir = target / "tests"
    if not tests_dir.is_dir():
        return 0.0, {}
    with tempfile.TemporaryDirectory(prefix="tf-cover-") as tmp:
        runner = Path(tmp) / "tf_trace_runner.py"
        runner.write_text(
            "import sys\n"
            "sys.path.insert(0, '.')\n"
            "import unittest\n"
            "unittest.main(module=None, argv=['unittest', 'discover', '-s', 'tests', '-t', '.'])\n",
            encoding="utf-8",
        )
        proc = run_cmd(
            [sys.executable, "-m", "trace", "--count", "--missing",
             f"--coverdir={tmp}", str(runner)],
            cwd=target, timeout=300,
        )
        if proc.returncode != 0:
            return 0.0, {}
        total = covered = 0
        missed: dict[str, set[int]] = {}
        coverdir = Path(tmp)
        for cover in coverdir.rglob("*.cover"):
            mod = cover.name[: -len(".cover")]
            rel_path = Path(*mod.split(".")) .with_suffix(".py")
            full = target / rel_path
            if not full.is_file():
                continue  # stdlib / third-party module — not target code
            rel = str(rel_path).replace("\\", "/")
            if rel.startswith("tests/"):
                continue
            lines = cover.read_text(encoding="utf-8", errors="ignore").splitlines()
            missed_lines: set[int] = set()
            for line in lines:
                if line.startswith(">>>>>>"):
                    try:
                        missed_lines.add(int(line[6:].split(":", 1)[0].strip()))
                    except ValueError:
                        pass
                    total += 1
                elif re.match(r"^\s*\d+:", line):
                    total += 1
                    covered += 1
            if missed_lines:
                missed[rel] = missed_lines
        ratio = (covered / total) if total else 0.0
        return ratio, missed


def review_target(target: Path, ticket: dict) -> dict:
    findings: list[dict] = []
    is_git = (target / ".git").is_dir()
    changed = git_changed_files(target) if is_git else []
    if not changed:
        from .common import python_files_under

        changed = python_files_under(target)
    modified = git_modified_lines(target) if is_git else {}

    for path in changed:
        rel = str(path.relative_to(target))
        try:
            text = path.read_text(encoding="utf-8")
        except OSError:
            continue
        lines = text.splitlines()
        if text and not text.endswith("\n"):
            findings.append({"severity": "Low", "file": rel, "line": len(lines),
                             "message": "file does not end with a newline", "valid": True})
        # unused imports via AST
        try:
            tree = ast.parse(text)
            imported: dict[str, int] = {}
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for a in node.names:
                        imported[(a.asname or a.name).split(".")[0]] = node.lineno
                elif isinstance(node, ast.ImportFrom):
                    for a in node.names:
                        imported[a.asname or a.name] = node.lineno
            used = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)}
            used |= {n.attr for n in ast.walk(tree) if isinstance(n, ast.Attribute)}
            for name, lineno in imported.items():
                if name not in used and name != "*":
                    findings.append({"severity": "Low", "file": rel, "line": lineno,
                                     "message": f"unused import: {name}", "valid": True})
        except SyntaxError:
            pass
        for n, line in enumerate(lines, start=1):
            if len(line) > MAX_LINE_LENGTH:
                findings.append({"severity": "Low", "file": rel, "line": n,
                                 "message": f"line exceeds {MAX_LINE_LENGTH} characters ({len(line)})",
                                 "valid": True})
            if "\t" in line:
                findings.append({"severity": "Low", "file": rel, "line": n,
                                 "message": "tab indentation", "valid": True})
            m = SECRET_ASSIGN.search(line)
            if m and SECRET_NAMES.search(m.group("name")):
                findings.append({"severity": "High", "file": rel, "line": n,
                                 "message": f"hardcoded secret assigned to '{m.group('name')}'",
                                 "valid": True})
            elif SECRET_MENTION.search(line) and SECRET_NAMES.search(line):
                mm = SECRET_MENTION.search(line)
                findings.append({"severity": "Low", "file": rel, "line": n,
                                 "message": f"possible secret '{mm.group('name')}' assigned from a call — needs human check",
                                 "valid": False})
            if TODO_RE.search(line) and ("#" in line or '"""' in line or "'''" in line):
                findings.append({"severity": "Medium", "file": rel, "line": n,
                                 "message": f"unresolved marker left in code: {TODO_RE.search(line).group(0)}",
                                 "valid": True})

    # coverage of modified lines
    if modified:
        _ratio, missed = measure_coverage(target)
        for rel, lines_no in modified.items():
            uncovered = sorted(lines_no & missed.get(rel, set()))
            for ln in uncovered:
                findings.append({"severity": "Medium", "file": rel, "line": ln,
                                 "message": "modified line not covered by the test-suite",
                                 "valid": True})
    elif is_git:
        findings.append({"severity": "Low", "file": "", "line": 0,
                         "message": "no modified Python lines found — coverage of changes not measurable",
                         "valid": False})

    order = {"High": 0, "Medium": 1, "Low": 2}
    findings.sort(key=lambda f: (order[f["severity"]], f["file"], f["line"]))
    return {
        "ticket": {
            "id": ticket["id"],
            "title": ticket["title"],
            "source": ticket.get("source", "ticket.json"),
            "change_type": ticket.get("change_type"),
        },
        "target": str(target),
        "findings": findings,
        "summary": {
            "high": sum(1 for f in findings if f["severity"] == "High"),
            "medium": sum(1 for f in findings if f["severity"] == "Medium"),
            "low": sum(1 for f in findings if f["severity"] == "Low"),
            "open_valid_high_medium": sum(
                1 for f in findings if f["valid"] and f["severity"] in ("High", "Medium")
            ),
        },
    }


def cmd_review(target: str, ticket_path: str, out_path: str | None = None) -> dict:
    ticket = load_ticket(ticket_path)
    target_dir = Path(target)
    if not target_dir.is_dir():
        raise UsageError(f"review: target not found: {target}")
    report = review_target(target_dir, ticket)
    dest = Path(out_path) if out_path else Path("review.json")
    dest.parent.mkdir(parents=True, exist_ok=True)
    write_json(dest, report)
    return {"report": report, "review": str(dest)}


def main(argv: list[str]) -> int:
    import argparse

    p = argparse.ArgumentParser(prog="ticketforge review")
    p.add_argument("--target", required=True)
    p.add_argument("--ticket", required=True)
    p.add_argument("--out", default=None)
    args = p.parse_args(argv)
    try:
        result = cmd_review(args.target, args.ticket, args.out)
    except UsageError as exc:
        print(f"review: {exc}", file=sys.stderr)
        return 2
    s = result["report"]["summary"]
    print(f"review: {s['high']} High, {s['medium']} Medium, {s['low']} Low "
          f"({s['open_valid_high_medium']} valid High/Medium open)")
    print(f"review: wrote {result['review']}")
    return 0
