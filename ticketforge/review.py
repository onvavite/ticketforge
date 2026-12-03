"""`ticketforge review` — rule-based local reviewer + line coverage of changes.

Rules
- secret: a string literal assigned to a secret-looking name -> High, valid.
  A secret-looking name assigned from a call / env lookup -> Low, valid=False
  (needs a human look, not an auto-block). Keyword arguments, parameter
  defaults and concatenated string literals are reviewed like assignments.
  Detection is AST-based: only real assignments count, so a secret-looking
  line inside a string literal (test fixtures, documentation) is not flagged.
- unresolved markers (the tokens listed in ``TODO_RE``) left in a comment or
  in a module / class / function docstring -> Medium, valid. Marker text
  inside any other string literal is not a marker left in code, so it is
  not flagged.
- style: line > 100 chars, tab indentation, missing trailing newline,
  unused import -> Low, valid.
- coverage: modified lines (git diff) not executed by the target test-suite
  -> Medium, valid. The measured lines come from the ``coverage json`` report
  given with ``--coverage-json`` when there is one (the gate measures before
  it reviews), and are otherwise measured with stdlib ``trace``; a measurement
  that times out is reported as a Low, invalid finding, never raised. A file
  the report measures with no missing line at all is covered, and a file
  outside the measured scope (``tests/``) is not reported as unmeasured.

CI/config files: a changed workflow is scanned for a weakened gate — a lower
``fail-under``, ``continue-on-error`` on the step that runs the gate, a
removed ``ticketforge gate`` invocation, or a workflow deleted along with
the gate it carried -> Medium, valid. The workflow is read step by step and
with its comments thrown away: a ``continue-on-error`` setting only weakens
the gate when it sits on the step that runs it, and a command a comment
disables does not run any more. Any other changed config file gets a Low,
invalid "manual review" marker. Every examined path is listed in the report
under ``config_files``.

Scope: without ``--diff-base`` the review covers the working-tree diff
(falling back to every Python file under the target). With
``--diff-base <sha>`` it covers only the files — and lines — changed
between that commit and HEAD, so a PR gate evaluates what the PR
actually changes and never blocks on pre-existing debt in touched files.
A rename-only PR changes no line, and is reviewed as changing none.

The ticket (id + title + source) is embedded in the report (J12).
"""

from __future__ import annotations

import ast
import io
import re
import subprocess
import sys
import tempfile
import tokenize
from pathlib import Path

from .common import UsageError, load_ticket, read_json, run_cmd, write_json

SECRET_NAMES = re.compile(r"(api[_-]?key|password|passwd|secret|private[_-]?key|token)", re.IGNORECASE)
SECRET_ASSIGN = re.compile(
    r"""(?P<name>[A-Za-z_][A-Za-z0-9_]*)\s*=\s*(?P<value>['"][^'"]{8,}['"])"""
)
SECRET_MENTION = re.compile(r"(?P<name>[A-Za-z_][A-Za-z0-9_]*)\s*=\s*(?P<value>[A-Za-z_][\w.]*\()")
TODO_RE = re.compile(r"\b(TODO|FIXME|XXX|HACK)\b")
MAX_LINE_LENGTH = 100

# CI / configuration paths the reviewer also examines (finding 9).
CONFIG_SUFFIXES = (".yml", ".yaml", ".toml")
GATE_INVOCATION_RE = re.compile(r"ticketforge\s+gate")
FAIL_UNDER_RE = re.compile(r"fail-under[=\s]+(?P<value>[\d.]+)")
CONTINUE_ON_ERROR_RE = re.compile(r"continue-on-error:\s*['\"]?true")
COVERAGE_FLOOR = 80
# A steps block (`    steps:` then one list item per step).
STEPS_BLOCK_RE = re.compile(r"^\s*steps:\s*(#.*)?$")
STEP_ITEM_RE = re.compile(r"^(?P<indent>\s*)-\s+\S")
# Paths the suite measures nothing for: the coverage report scopes its
# source to the shipped package, so a test file has no measured line.
UNMEASURED_SCOPE_PREFIX = "tests/"


def _is_config_path(rel: str) -> bool:
    """True for a CI file (anything under ``.github/``) or a config file."""
    return rel.startswith(".github/") or rel.endswith(CONFIG_SUFFIXES)


def _changed_paths(target: Path, base: str | None = None) -> tuple[list[str], bool]:
    """Relative paths changed against `base` (or in the working tree).

    Returns (paths, from_status): ``from_status`` is True when the listing
    came from ``git status --porcelain`` (no HEAD diff available), in which
    case a path that no longer exists is not a file to review.
    """
    if base is not None:
        proc = run_cmd(["git", "-C", str(target), "diff", "--name-only", f"{base}...HEAD"], timeout=60)
        if proc.returncode != 0:
            raise UsageError(f"review: cannot diff against base {base}: {proc.stderr.strip()}")
        return [line.strip() for line in proc.stdout.splitlines() if line.strip()], False
    proc = run_cmd(["git", "-C", str(target), "diff", "--name-only", "HEAD"], timeout=60)
    if proc.returncode != 0:
        proc = run_cmd(["git", "-C", str(target), "status", "--porcelain"], timeout=60)
        if proc.returncode != 0:
            return [], True
        paths = [line[3:].strip().strip('"') for line in proc.stdout.splitlines()]
        return [p for p in paths if p], True
    return [line.strip() for line in proc.stdout.splitlines() if line.strip()], False


def git_changed_files(target: Path, base: str | None = None) -> list[Path]:
    """Changed .py files: the working-tree diff, or — when `base` is a
    commit SHA (a PR base) — the files changed between it and HEAD."""
    paths, from_status = _changed_paths(target, base)
    files = [target / p for p in paths if p.endswith(".py")]
    return [f for f in files if not from_status or f.is_file()]


def git_changed_config_files(target: Path, base: str | None = None) -> list[Path]:
    """Changed CI/config files: anything under ``.github/``, plus modified
    ``*.yml`` / ``*.yaml`` / ``*.toml`` files. Reviewed alongside the Python
    files so a PR that only weakens the gate cannot slip through."""
    paths, from_status = _changed_paths(target, base)
    files = [target / p for p in paths if _is_config_path(p)]
    return [f for f in files if not from_status or f.is_file()]


def _base_config_text(target: Path, rel: str, base: str | None) -> str:
    """Content of a config file at `base` (or at HEAD), "" when absent."""
    spec = f"{base}:{rel}" if base is not None else f"HEAD:{rel}"
    proc = run_cmd(["git", "-C", str(target), "show", spec], timeout=30)
    return proc.stdout if proc.returncode == 0 else ""


def _is_comment_line(line: str) -> bool:
    """True for a YAML comment line and for a commented-out shell command.

    A line that starts with ``#`` runs nothing wherever it sits: at the
    mapping level it is a YAML comment, and inside a ``run:`` block it is a
    comment the *shell* discards.
    """
    return line.lstrip().startswith("#")


def _workflow_steps(lines: list[str]) -> list[list[tuple[int, str]]]:
    """(line number, line) pairs of a workflow, grouped per job step.

    A step is the block a list item (``- name:`` / ``- uses:`` / ``- run:``)
    opens: it owns every line indented deeper, until the next item at the
    same indentation, the end of its ``steps:`` block (a line indented less
    than the steps), or the next ``steps:`` block of another job. Empty when
    the file carries no ``steps:`` key — a config that is not a workflow has
    no step to blame.
    """
    steps: list[list[tuple[int, str]]] = []
    current: list[tuple[int, str]] | None = None
    indent: int | None = None
    in_block = False
    for lineno, line in enumerate(lines, start=1):
        if STEPS_BLOCK_RE.match(line):
            if current:
                steps.append(current)
            current, indent, in_block = None, None, True
            continue
        if not in_block or not line.strip():
            continue
        pad = len(line) - len(line.lstrip())
        item = STEP_ITEM_RE.match(line)
        if indent is None:
            if item is None:
                continue  # context line before the first step
            indent = pad
            current = []  # the first item opens the first step
        elif pad < indent:
            in_block = False  # the steps block is over
            continue
        elif pad == indent and item is not None:
            if current:
                steps.append(current)
            current = []
        if current is not None:
            current.append((lineno, line))
    if current:
        steps.append(current)
    return steps


def _live_entries(step: list[tuple[int, str]]) -> list[tuple[int, str]]:
    """A step's entries without the lines a comment disables."""
    return [(lineno, line) for lineno, line in step
            if not _is_comment_line(line)]


def _invokes_gate(lines: list[str]) -> bool:
    """True when a step of the workflow still runs the gate command.

    Only the live lines of a step count: a command a comment disables is
    still written text, but it no longer runs the gate.
    """
    for step in _workflow_steps(lines):
        for _lineno, line in _live_entries(step):
            if GATE_INVOCATION_RE.search(line):
                return True
    return False


def _floor_values(lines: list[str]) -> list[float]:
    """Coverage floors carried by the non-comment lines of `lines`."""
    values: list[float] = []
    for line in lines:
        if _is_comment_line(line):
            continue
        found = FAIL_UNDER_RE.search(line)
        if found:
            values.append(float(found.group("value")))
    return values


def _enforces_floor(lines: list[str]) -> bool:
    """True when a live line still enforces a floor at or above the minimum."""
    return any(value >= COVERAGE_FLOOR for value in _floor_values(lines))


def _deleted_config_findings(rel: str, base_lines: list[str],
                             is_workflow: bool) -> list[dict]:
    """Findings for a config file this change emptied or deleted.

    Whatever the base carried left with the file: the gate invocation, the
    coverage floor, or the workflow itself. A file that carried none of
    those is only worth the Low manual-review marker.
    """
    reasons: list[str] = []
    if _invokes_gate(base_lines):
        reasons.append("a `ticketforge gate` invocation")
    if _enforces_floor(base_lines):
        reasons.append(f"a coverage floor of at least {COVERAGE_FLOOR}")
    if is_workflow:
        reasons.append("a CI workflow")
    findings: list[dict] = []
    if reasons:
        findings.append({
            "severity": "Medium", "file": rel, "line": 1,
            "message": (
                f"deleted {'CI workflow' if is_workflow else 'config file'} "
                f"{rel} — it carried " + " and ".join(reasons)
                + " at the base commit"),
            "valid": True})
    findings.append({"severity": "Low", "file": rel, "line": 1,
                     "message": f"changed CI/config file — manual review: {rel}",
                     "valid": False})
    return findings


def _config_findings(target: Path, paths: list[Path], base: str | None) -> list[dict]:
    """Findings for changed CI/config files.

    A workflow is checked for a gate weakened by *this* change: a line that
    already existed at the base is not a weakening, so unrelated PRs are not
    blamed for debt that predates them. The workflow is read step by step,
    comments thrown away: a ``continue-on-error`` setting only weakens the
    gate when it sits on the step that runs it, and a command a comment
    disables no longer runs the gate. A workflow whose content is gone is
    reported, not skipped. Every examined file also gets a Low, invalid
    "manual review" marker — the reviewer cannot judge a YAML edit line by
    line.
    """
    findings: list[dict] = []
    for path in paths:
        rel = str(path.relative_to(target)).replace("\\", "/")
        try:
            text = path.read_text(encoding="utf-8")
        except OSError:
            text = ""
        base_text = _base_config_text(target, rel, base)
        base_lines = base_text.splitlines()
        lines = text.splitlines()
        is_workflow = rel.startswith(".github/workflows/") and rel.endswith(
            (".yml", ".yaml"))
        if not text:
            if not base_text:
                continue  # nothing here and nothing at the base: nothing to review
            findings.extend(_deleted_config_findings(rel, base_lines, is_workflow))
            continue
        added = {n for n, line in enumerate(lines, start=1)
                 if line not in base_lines}
        if is_workflow:
            lowered: list[dict] = []
            for lineno in sorted(added):
                line = lines[lineno - 1]
                if _is_comment_line(line):
                    continue
                found = FAIL_UNDER_RE.search(line)
                if found and float(found.group("value")) < COVERAGE_FLOOR:
                    lowered.append({
                        "severity": "Medium", "file": rel, "line": lineno,
                        "message": (
                            f"workflow weakens the gate: fail-under="
                            f"{found.group('value')} is below the "
                            f"{COVERAGE_FLOOR} floor"),
                        "valid": True})
            findings.extend(lowered)
            for step in _workflow_steps(lines):
                live = _live_entries(step)
                runs_gate = any(GATE_INVOCATION_RE.search(line)
                                for _lineno, line in live)
                for lineno, line in live:
                    if (lineno in added and runs_gate
                            and CONTINUE_ON_ERROR_RE.search(line)):
                        findings.append({
                            "severity": "Medium", "file": rel, "line": lineno,
                            "message": (
                                "workflow sets continue-on-error on a step that "
                                "runs the gate — a failing gate would not fail the job"),
                            "valid": True})
            if not _invokes_gate(lines) and _invokes_gate(base_lines):
                # The gate invocation disappeared: report it on the first
                # line this change introduced, or on the file when the whole
                # file was replaced.
                first = min(added) if added else 1
                findings.append({
                    "severity": "Medium", "file": rel, "line": first,
                    "message": "workflow no longer invokes `ticketforge gate`",
                    "valid": True})
            elif (not lowered and _enforces_floor(base_lines)
                    and not _enforces_floor(lines)):
                # The line that carried the floor is gone without being
                # replaced by a weaker one.
                first = min(added) if added else 1
                findings.append({
                    "severity": "Medium", "file": rel, "line": first,
                    "message": (
                        f"workflow no longer enforces the coverage floor "
                        f"(fail-under >= {COVERAGE_FLOOR})"),
                    "valid": True})
        findings.append({"severity": "Low", "file": rel, "line": 1,
                         "message": f"changed CI/config file — manual review: {rel}",
                         "valid": False})
    return findings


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


def _parse_cover_file(text: str) -> tuple[set[int], int, int]:
    """(unexecuted line numbers, executable lines, executed lines).

    A stdlib ``trace`` ``.cover`` file mirrors its source line by line, in
    order: line N of the file is line N of the module. A line starting with
    ``>>>>>>`` is an *executable* line that was never executed, a line
    starting with a hit count (``   12:``) was executed. Blank and
    non-executable lines carry neither prefix, so they count for neither.
    """
    missed: set[int] = set()
    total = covered = 0
    for lineno, line in enumerate(text.splitlines(), start=1):
        if line.startswith(">>>>>>"):
            missed.add(lineno)
            total += 1
        elif re.match(r"^\s*\d+:", line):
            total += 1
            covered += 1
    return missed, total, covered


def _missing_lines_from_coverage_json(path: Path) -> tuple[dict[str, set[int]], float | None]:
    """Read `coverage json` output: ({relpath: missing lines}, ratio|None).

    The ratio comes from ``totals.percent_covered`` (None when the file has
    no totals block). Paths are normalised to `/` separators, and a file is
    matched either by its exact relative path or by a path that ends with it
    — the JSON records paths relative to the directory coverage ran in,
    which is not always the review target.
    """
    data = read_json(path)
    files = data.get("files")
    if not isinstance(files, dict):
        files = {}
    missed: dict[str, set[int]] = {}
    for name, info in files.items():
        missing = info.get("missing_lines") if isinstance(info, dict) else None
        if missing is None:
            continue  # the report says nothing about this file
        rel = str(name).replace("\\", "/").lstrip("./")
        # An empty list is data, not an absence: the file is fully covered.
        missed[rel] = set(missing)
    ratio = None
    totals = data.get("totals")
    if isinstance(totals, dict):
        percent = totals.get("percent_covered")
        if isinstance(percent, (int, float)):
            ratio = percent / 100.0
    return missed, ratio


def _lookup_missing_lines(index: dict[str, set[int]], rel: str) -> set[int] | None:
    """Missing lines for `rel` in a coverage.json index, or None if absent.

    ``coverage json`` records paths relative to the directory coverage ran
    in, which is not necessarily the review target, so a path ending with
    the relative path is accepted as the same file.
    """
    if rel in index:
        return index[rel]
    for name, missing in index.items():
        if name == rel or name.endswith("/" + rel):
            return missing
    return None


def _measured_missing_lines(target: Path) -> tuple[float, dict[str, set[int]], str | None]:
    """Run the suite under trace: (ratio, missed lines, failure note).

    ``failure`` is None on success. A run that exceeds its timeout is NOT
    raised: the caller reports it as a Low, invalid finding instead, because
    a measurement that never finished must not fail the whole review.
    """
    tests_dir = target / "tests"
    if not tests_dir.is_dir():
        return 0.0, {}, None
    with tempfile.TemporaryDirectory(prefix="tf-cover-") as tmp:
        runner = Path(tmp) / "tf_trace_runner.py"
        runner.write_text(
            "import sys\n"
            "sys.path.insert(0, '.')\n"
            "import unittest\n"
            "unittest.main(module=None, argv=['unittest', 'discover', '-s', 'tests', '-t', '.'])\n",
            encoding="utf-8",
        )
        try:
            proc = run_cmd(
                [sys.executable, "-m", "trace", "--count", "--missing",
                 f"--coverdir={tmp}", str(runner)],
                cwd=target, timeout=300,
            )
        except subprocess.TimeoutExpired:
            return 0.0, {}, ("coverage measurement timed out after 300s — "
                             "modified-line coverage not verified")
        if proc.returncode != 0:
            return 0.0, {}, None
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
            lines = cover.read_text(encoding="utf-8", errors="ignore")
            missed_lines, n_total, n_covered = _parse_cover_file(lines)
            total += n_total
            covered += n_covered
            if missed_lines:
                missed[rel] = missed_lines
        ratio = (covered / total) if total else 0.0
        return ratio, missed, None


def measure_coverage(target: Path) -> tuple[float, dict[str, set[int]]]:
    """Run the target tests under stdlib ``trace``; return (ratio, missed lines).

    missed lines: {relpath: set of line numbers never executed}.
    Only modules that are files of the target itself (outside ``tests/``)
    count — the stdlib / unittest modules traced along the way are ignored.
    Note the tests must exercise the code in-process (import + call) for a
    line to count: subprocess-based CLI tests cannot be traced by the parent.
    A run that times out yields (0.0, {}) — see ``_measured_missing_lines``,
    which reports the timeout to the reviewer.
    """
    return _measured_missing_lines(target)[:2]


def _secret_finding(name: str, rel: str, node: ast.expr, severity: str,
                    message: str, valid: bool, name_line: int | None = None) -> dict:
    """A secret finding located on the source span of `node`.

    ``line`` .. ``end_line`` is the span of the value itself, not of the
    statement that binds it: a keyword argument or a continuation line
    inside a multi-line call/assignment is where the secret really is.
    ``name_line`` is where the binding's name sits — the assignment target,
    the keyword argument, the parameter — so a change that renames the
    binding is recognised even when the literal it binds to is untouched.
    """
    line = node.lineno
    end_line = node.end_lineno
    if end_line is None or end_line < line:
        end_line = line
    found = {"severity": severity, "file": rel, "line": line, "end_line": end_line,
             "message": message, "valid": valid}
    if name_line is not None:
        found["name_line"] = name_line
    return found


def _static_string(value: ast.expr) -> str | None:
    """The string `value` evaluates to when every part is a literal, else None.

    ``ast.literal_eval`` cannot do this: on Python 3.11/3.12 it refuses an
    explicit ``"a" + "b"`` (``ValueError: malformed node or string``), only
    implicit adjacency is folded by the parser into a single ``Constant``.
    So the concatenation tree is walked here instead, and any dynamic side
    (``"prefix-" + get_key()``) makes the whole value non-literal.
    """
    if isinstance(value, ast.Constant) and isinstance(value.value, str):
        return value.value
    if isinstance(value, ast.BinOp) and isinstance(value.op, ast.Add):
        left = _static_string(value.left)
        right = _static_string(value.right)
        if left is None or right is None:
            return None
        return left + right
    return None


def _secret_value_finding(value: ast.expr, name: str, rel: str,
                          name_line: int | None = None) -> dict | None:
    """Finding for a secret-looking `name` bound to `value`, or None."""
    if isinstance(value, ast.Constant) and isinstance(value.value, str):
        if len(value.value) >= 8:
            return _secret_finding(name, rel, value, "High",
                                   f"hardcoded secret assigned to '{name}'", True,
                                   name_line)
        return None
    if isinstance(value, ast.IfExp):
        return (_secret_value_finding(value.body, name, rel, name_line)
                or _secret_value_finding(value.orelse, name, rel, name_line))
    if isinstance(value, ast.BinOp):
        # A concatenation of string literals is still a hardcoded secret;
        # a value built from anything dynamic is not.
        literal = _static_string(value)
        if literal is not None and len(literal) >= 8:
            return _secret_finding(
                name, rel, value, "High",
                f"hardcoded secret assigned to '{name}' "
                f"(concatenated literal, {len(literal)} chars)", True,
                name_line)
        return None
    if isinstance(value, ast.Call):
        return _secret_finding(
            name, rel, value, "Low",
            f"possible secret '{name}' assigned from a call — needs human check",
            False, name_line)
    return None


def _check_secret_target(target: ast.expr, value: ast.expr, rel: str,
                         findings: list[dict]) -> None:
    """Append a finding when `target` is a secret-looking name bound to `value`."""
    names: list[tuple[str, ast.expr]] = []
    if isinstance(target, ast.Name):
        names = [(target.id, target)]
    elif isinstance(target, ast.Attribute):
        names = [(target.attr, target)]
    elif isinstance(target, (ast.Tuple, ast.List)):
        names = [(e.id, e) for e in target.elts if isinstance(e, ast.Name)]
        names += [(e.attr, e) for e in target.elts if isinstance(e, ast.Attribute)]
    for name, node in names:
        if SECRET_NAMES.search(name):
            found = _secret_value_finding(value, name, rel, node.lineno)
            if found is not None:
                findings.append(found)


def _secret_default_findings(node: ast.AST, rel: str) -> list[dict]:
    """Findings for secret-looking parameter defaults of a function/lambda.

    ``args.defaults`` covers the trailing positional parameters
    (``posonlyargs`` + ``args``); ``kw_defaults`` is index-aligned with
    ``kwonlyargs`` and holds ``None`` where a keyword-only parameter has no
    default. A secret hardcoded as a default is bound in the function
    signature, so it is reviewed exactly like an assignment.
    """
    args = node.args
    positional = list(args.posonlyargs) + list(args.args)
    pairs = list(zip(positional[len(positional) - len(args.defaults):], args.defaults))
    pairs += [(arg, default)
              for arg, default in zip(args.kwonlyargs, args.kw_defaults)
              if default is not None]
    findings: list[dict] = []
    for arg, default in pairs:
        if SECRET_NAMES.search(arg.arg):
            found = _secret_value_finding(default, arg.arg, rel, arg.lineno)
            if found is not None:
                findings.append(found)
    return findings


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
                _check_secret_target(target, node.value, rel, findings)
        elif isinstance(node, ast.AnnAssign) and node.value is not None:
            _check_secret_target(node.target, node.value, rel, findings)
        elif isinstance(node, ast.Call):
            for kw in node.keywords:
                if kw.arg is not None and SECRET_NAMES.search(kw.arg):
                    found = _secret_value_finding(kw.value, kw.arg, rel,
                                                  kw.lineno)
                    if found is not None:
                        findings.append(found)
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
            findings.extend(_secret_default_findings(node, rel))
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


def _docstrings(tree: ast.AST) -> list[ast.Constant]:
    """The docstring literals of the module, its classes and its functions.

    Only a docstring counts — the first ``Expr(Constant(str))`` of a body.
    Every other string literal is data (a fixture, a message, a doc example)
    and is deliberately left out.
    """
    found: list[ast.Constant] = []
    for node in ast.walk(tree):
        if not isinstance(node, (ast.Module, ast.ClassDef,
                                 ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        body = node.body
        if not body or not isinstance(body[0], ast.Expr):
            continue
        doc = body[0].value
        if not (isinstance(doc, ast.Constant) and isinstance(doc.value, str)):
            continue
        found.append(doc)
    return found


def docstring_line_numbers(text: str) -> set[int]:
    """Line numbers covered by a docstring of the module / a class / a function.

    A ``#`` inside a docstring is text, not a comment: the resolver needs to
    know those lines before it edits one of them. A file that does not parse
    has no known docstring, so the set is empty.
    """
    numbers: set[int] = set()
    try:
        tree = ast.parse(text)
    except SyntaxError:
        return numbers
    for doc in _docstrings(tree):
        numbers.update(range(doc.lineno, (doc.end_lineno or doc.lineno) + 1))
    return numbers


def _docstring_todo_findings(tree: ast.AST, rel: str) -> list[dict]:
    """Markers left in the docstrings of the module, classes and functions."""
    findings: list[dict] = []
    for doc in _docstrings(tree):
        for match in TODO_RE.finditer(doc.value):
            line = doc.lineno + doc.value[:match.start()].count("\n")
            findings.append({"severity": "Medium", "file": rel, "line": line,
                             "message": f"unresolved marker left in code: {match.group(0)}",
                             "valid": True})
    return findings


def _todo_findings(text: str, rel: str, tree: ast.AST | None) -> list[dict]:
    """Markers left in comments, and in docstrings when the file parses.

    Marker text inside a plain string literal (test fixtures, messages)
    is not a marker left in code, so it is not flagged. When the file does
    not parse, the coarse line scan is the only thing left.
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
    if tree is not None:
        findings.extend(_docstring_todo_findings(tree, rel))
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


def _finding_touches_changed_lines(finding: dict, modified: dict[str, set[int]]) -> bool:
    """True when the finding's source span — or the name it binds — crosses
    a changed line.

    A secret finding points at its value, so a PR that only renames the
    binding above an untouched literal changes none of the value's lines:
    the binding's own line is what the change touches, and it keeps the
    finding. Findings without an ``end_line`` are single-line findings;
    findings whose file was not changed at all never touch a changed line.
    """
    changed = modified.get(finding["file"])
    if not changed:
        return False
    if finding.get("name_line") in changed:
        return True
    return any(finding["line"] <= ln <= finding.get("end_line", finding["line"])
               for ln in changed)


def review_target(target: Path, ticket: dict, base: str | None = None,
                  coverage_json: str | None = None) -> dict:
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
    config_paths = git_changed_config_files(target, base) if is_git else []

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
            findings.extend(_todo_findings(text, rel, tree))
        else:
            findings.extend(_regex_secret_findings(lines, rel))
            findings.extend(_todo_findings(text, rel, tree))
        for n, line in enumerate(lines, start=1):
            if len(line) > MAX_LINE_LENGTH:
                findings.append({"severity": "Low", "file": rel, "line": n,
                                 "message": f"line exceeds {MAX_LINE_LENGTH} characters ({len(line)})",
                                 "valid": True})
            if "\t" in line:
                findings.append({"severity": "Low", "file": rel, "line": n,
                                 "message": "tab indentation", "valid": True})

    if base is not None:
        # PR scope: only findings on lines the PR actually changed —
        # pre-existing debt in a touched file must not block the PR. The
        # filter applies whenever a base was asked for, including when the
        # PR changes no line at all (a pure rename): an empty modified-line
        # map means "this PR changed no line", not "review the whole file".
        findings = [f for f in findings if _finding_touches_changed_lines(f, modified)]

    # CI/config files are added after the line filter: they are selected from
    # the PR diff itself, so a file the PR does not touch is never examined.
    findings.extend(_config_findings(target, config_paths, base))

    # coverage of modified lines. The preferred source is the coverage.json
    # the suite run already produced (the gate measures before reviewing),
    # so the suite is not played a second time under `trace`; `trace` stays
    # the fallback for local usage and for the `run` pipeline.
    if coverage_json is not None:
        index, _ratio = _missing_lines_from_coverage_json(Path(coverage_json))
        for rel in sorted(modified):
            if rel.startswith(UNMEASURED_SCOPE_PREFIX):
                continue  # outside the measured scope: the suite measures the package
            missing = _lookup_missing_lines(index, rel)
            if missing is None:
                findings.append({"severity": "Low", "file": rel, "line": 0,
                                 "message": f"no coverage data for {rel}",
                                 "valid": False})
                continue
            for ln in sorted(modified[rel] & missing):
                findings.append({"severity": "Medium", "file": rel, "line": ln,
                                 "message": "modified line not covered by the test-suite",
                                 "valid": True})
    elif modified:
        _ratio, missed, failure = _measured_missing_lines(target)
        if failure is not None:
            findings.append({"severity": "Low", "file": "", "line": 0,
                             "message": failure,
                             "valid": False})
        for rel, lines_no in modified.items():
            for ln in sorted(lines_no & missed.get(rel, set())):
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
        "config_files": [str(p.relative_to(target)).replace("\\", "/")
                         for p in config_paths],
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
               base: str | None = None, coverage_json: str | None = None) -> dict:
    ticket = load_ticket(ticket_path)
    target_dir = Path(target)
    if not target_dir.is_dir():
        raise UsageError(f"review: target not found: {target}")
    report = review_target(target_dir, ticket, base=base, coverage_json=coverage_json)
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
    p.add_argument("--coverage-json", default=None,
                   help="read missing lines from this `coverage json` file instead of "
                        "re-running the suite under trace")
    args = p.parse_args(argv)
    try:
        result = cmd_review(args.target, args.ticket, args.out,
                            base=args.diff_base, coverage_json=args.coverage_json)
    except UsageError as exc:
        print(f"review: {exc}", file=sys.stderr)
        return 2
    s = result["report"]["summary"]
    print(f"review: {s['high']} High, {s['medium']} Medium, {s['low']} Low "
          f"({s['open_valid_high_medium']} valid High/Medium open)")
    print(f"review: wrote {result['review']}")
    return 0
