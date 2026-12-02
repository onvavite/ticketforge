"""`ticketforge review` — rule-based local reviewer + line coverage of changes.

Rules
- secret: a string literal assigned to a secret-looking name -> High, valid.
  A secret-looking name assigned from a call / env lookup -> Low, valid=False
  (needs a human look, not an auto-block). Detection is AST-based: only
  real assignments count, so a secret-looking line inside a string literal
  (test fixtures, documentation) is not flagged.
- TODO/FIXME left in changed code -> Medium, valid. Detection is
  token-based: only markers in comments count, so marker
  text inside a plain string literal is not flagged.
- style: line > 100 chars, tab indentation, missing trailing newline,
  unused import -> Low, valid.
- coverage: modified lines (git diff) not executed by the target test-suite
  (measured with stdlib ``trace``) -> Medium, valid.

Scope: without ``--diff-base`` the review covers the working-tree diff
(falling back to every Python file under the target). With
``--diff-base <sha>`` it covers only the files — and lines — changed
between that commit and HEAD, so a PR gate evaluates what the PR
actually changes and never blocks on pre-existing debt in touched files.

The ticket (id + title + source) is embedded in the report (J12).
"""

from __future__ import annotations

import ast
import io
import re
import sys
import tempfile
import tokenize
from pathlib import Path

from .common import UsageError, load_ticket, run_cmd, write_json

SECRET_NAMES = re.compile(r"(api[_-]?key|password|passwd|secret|private[_-]?key|token)", re.IGNORECASE)
SECRET_ASSIGN = re.compile(
    r"""(?P<name>[A-Za-z_][A-Za-z0-9_]*)\s*=\s*(?P<value>['"][^'"]{8,}['"])"""
)
SECRET_MENTION = re.compile(r"(?P<name>[A-Za-z_][A-Za-z0-9_]*)\s*=\s*(?P<value>[A-Za-z_][\w.]*\()")
TODO_RE = re.compile(r"\b(TODO|FIXME|XXX|HACK)\b")
MAX_LINE_LENGTH = 100


def git_changed_files(target: Path, base: str | None = None) -> list[Path]:
    """Changed .py files: the working-tree diff, or — when `base` is a
    commit SHA (a PR base) — the files changed between it and HEAD."""
    if base is not None:
        proc = run_cmd(["git", "-C", str(target), "diff", "--name-only", f"{base}...HEAD"], timeout=60)
        if proc.returncode != 0:
            raise UsageError(f"review: cannot diff against base {base}: {proc.stderr.strip()}")
        return [target / line.strip() for line in proc.stdout.splitlines() if line.strip().endswith(".py")]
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


def git_modified_lines(target: Path, base: str | None = None) -> dict[str, set[int]]:
    """{relpath: set of new-file line numbers} from `git diff -U0`."""
    if base is not None:
        proc = run_cmd(["git", "-C", str(target), "diff", "-U0", f"{base}...HEAD", "--", "*.py"], timeout=60)
        if proc.returncode != 0:
            raise UsageError(f"review: cannot diff against base {base}: {proc.stderr.strip()}")
    else:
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


def _secret_value_finding(value: ast.expr, name: str, rel: str, lineno: int) -> dict | None:
    """Finding for a secret-looking `name` bound to `value`, or None."""
    if isinstance(value, ast.Constant) and isinstance(value.value, str):
        if len(value.value) >= 8:
            return {"severity": "High", "file": rel, "line": lineno,
                    "message": f"hardcoded secret assigned to '{name}'", "valid": True}
        return None
    if isinstance(value, ast.IfExp):
        return (_secret_value_finding(value.body, name, rel, lineno)
                or _secret_value_finding(value.orelse, name, rel, lineno))
    if isinstance(value, ast.Call):
        return {"severity": "Low", "file": rel, "line": lineno,
                "message": f"possible secret '{name}' assigned from a call — needs human check",
                "valid": False}
    return None


def _check_secret_target(target: ast.expr, value: ast.expr, rel: str, lineno: int,
                         findings: list[dict]) -> None:
    """Append a finding when `target` is a secret-looking name bound to `value`."""
    names: list[str] = []
    if isinstance(target, ast.Name):
        names = [target.id]
    elif isinstance(target, ast.Attribute):
        names = [target.attr]
    elif isinstance(target, (ast.Tuple, ast.List)):
        names = [e.id for e in target.elts if isinstance(e, ast.Name)]
        names += [e.attr for e in target.elts if isinstance(e, ast.Attribute)]
    for name in names:
        if SECRET_NAMES.search(name):
            found = _secret_value_finding(value, name, rel, lineno)
            if found is not None:
                findings.append(found)


def _ast_secret_findings(tree: ast.AST, rel: str) -> list[dict]:
    """Hardcoded-secret findings from real assignments (AST).

    Only real assignments count: a line that merely *mentions* a
    secret-looking assignment inside a string literal (test fixtures,
    documentation) is not an assignment, so it is not flagged.
    """
    findings: list[dict] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign):
            for target in node.targets:
                _check_secret_target(target, node.value, rel, node.lineno, findings)
        elif isinstance(node, ast.AnnAssign) and node.value is not None:
            _check_secret_target(node.target, node.value, rel, node.lineno, findings)
        elif isinstance(node, ast.Call):
            for kw in node.keywords:
                if kw.arg is not None and SECRET_NAMES.search(kw.arg):
                    found = _secret_value_finding(kw.value, kw.arg, rel, node.lineno)
                    if found is not None:
                        findings.append(found)
    return findings


def _regex_secret_findings(lines: list[str], rel: str) -> list[dict]:
    """Line-regex secret scan, used only when the file does not parse."""
    findings: list[dict] = []
    for n, line in enumerate(lines, start=1):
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
    return findings


def _todo_findings(text: str, rel: str) -> list[dict]:
    """TODO/FIXME markers left in comments.

    Marker text inside a plain string literal (test fixtures, messages)
    is not a marker left in code, so it is not flagged.
    """
    findings: list[dict] = []
    try:
        tokens = list(tokenize.generate_tokens(io.StringIO(text).readline))
    except (tokenize.TokenError, SyntaxError, IndentationError):
        tokens = []
    if tokens:
        for tok in tokens:
            if tok.type == tokenize.COMMENT and TODO_RE.search(tok.string):
                findings.append({"severity": "Medium", "file": rel, "line": tok.start[0],
                                 "message": f"unresolved marker left in code: {TODO_RE.search(tok.string).group(0)}",
                                 "valid": True})
    else:
        for n, line in enumerate(text.splitlines(), start=1):
            if TODO_RE.search(line) and ("#" in line or '"""' in line or "'''" in line):
                findings.append({"severity": "Medium", "file": rel, "line": n,
                                 "message": f"unresolved marker left in code: {TODO_RE.search(line).group(0)}",
                                 "valid": True})
    return findings


def _unused_import_findings(tree: ast.AST, rel: str) -> list[dict]:
    """Unused imports (AST): one Low finding per unused import."""
    findings: list[dict] = []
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
    return findings


def review_target(target: Path, ticket: dict, base: str | None = None) -> dict:
    findings: list[dict] = []
    is_git = (target / ".git").is_dir()
    if base is not None:
        changed = git_changed_files(target, base) if is_git else []
        modified = git_modified_lines(target, base) if is_git else {}
    else:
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
        try:
            tree = ast.parse(text)
        except SyntaxError:
            tree = None
        if tree is not None:
            findings.extend(_unused_import_findings(tree, rel))
            findings.extend(_ast_secret_findings(tree, rel))
            findings.extend(_todo_findings(text, rel))
        else:
            findings.extend(_regex_secret_findings(lines, rel))
            findings.extend(_todo_findings(text, rel))
        for n, line in enumerate(lines, start=1):
            if len(line) > MAX_LINE_LENGTH:
                findings.append({"severity": "Low", "file": rel, "line": n,
                                 "message": f"line exceeds {MAX_LINE_LENGTH} characters ({len(line)})",
                                 "valid": True})
            if "\t" in line:
                findings.append({"severity": "Low", "file": rel, "line": n,
                                 "message": "tab indentation", "valid": True})

    if base is not None and modified:
        # PR scope: only findings on lines the PR actually changed —
        # pre-existing debt in a touched file must not block the PR.
        findings = [f for f in findings
                    if f["line"] in modified.get(f["file"], set())]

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


def cmd_review(target: str, ticket_path: str, out_path: str | None = None,
               base: str | None = None) -> dict:
    ticket = load_ticket(ticket_path)
    target_dir = Path(target)
    if not target_dir.is_dir():
        raise UsageError(f"review: target not found: {target}")
    report = review_target(target_dir, ticket, base=base)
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
    p.add_argument("--diff-base", default=None,
                   help="only review files/lines changed between this commit and HEAD (PR scope)")
    args = p.parse_args(argv)
    try:
        result = cmd_review(args.target, args.ticket, args.out, base=args.diff_base)
    except UsageError as exc:
        print(f"review: {exc}", file=sys.stderr)
        return 2
    s = result["report"]["summary"]
    print(f"review: {s['high']} High, {s['medium']} Medium, {s['low']} Low "
          f"({s['open_valid_high_medium']} valid High/Medium open)")
    print(f"review: wrote {result['review']}")
    return 0
