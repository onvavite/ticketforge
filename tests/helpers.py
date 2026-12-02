"""Shared helpers for the TicketForge CLI test suite.

Everything here is stdlib-only. Tests invoke the real CLI as a
subprocess (``python -m ticketforge ...``) from the repository root so
exit codes, stdout/stderr and on-disk artifacts are all exercised
exactly as a user / CI would see them.

Fixtures mirror the real change engine (``ticketforge/changes.py``):
tickets carry YAML front-matter (``id``, ``title``, ``change_type``,
``target_file``, ``acceptance_criteria``) and targets are flat modules
with a covering test-suite, so a full ``run`` can genuinely pass its
gate (tests green, coverage >= 0.80).
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile

# tests/ lives at <repo-root>/tests/ ; the repo root is its parent.
REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PACKAGE_DIR = os.path.join(REPO_ROOT, "ticketforge")
DEMO_APP = os.path.join(REPO_ROOT, "examples", "demo-app")
DEMO_TICKET_ADD_FUNCTION = os.path.join(
    REPO_ROOT, "examples", "demo-ticket-add-function.md")
DEMO_TICKET_ADD_FLAG = os.path.join(
    REPO_ROOT, "examples", "demo-ticket.md")
DEMO_TICKET_ADD_VALIDATION = os.path.join(
    REPO_ROOT, "examples", "demo-ticket-add-validation.md")

CLI_TIMEOUT = 180  # seconds; the full `run` pipeline gets more.

# Exit-code contract under test (verified against the implementation,
# ticketforge/common.py: EXIT_OK=0, EXIT_FAIL=1, EXIT_USAGE=2,
# EXIT_GATE_REFUSED=3 — the brief's scheme, NOT the scaffold docs'
# swapped 1/2 scheme; the implementation follows the brief).
USAGE_EXIT = 2
FAILURE_EXIT = 1
GATE_EXIT = 3


def run_cli(args, cwd=None, timeout=CLI_TIMEOUT, env=None, module="ticketforge"):
    """Run `python -m <module> <args>` from the repo root.

    Returns the CompletedProcess. Never raises on a non-zero exit:
    exit codes are part of the contract under test.

    Coverage: the CLI runs in a subprocess, so plain ``coverage run``
    on pytest would measure ~nothing. When the environment variable
    ``TICKETFORGE_COVERAGE=1`` is set (CI does this), the identical
    command is executed under ``coverage run --parallel-mode`` — same
    argv, same exit codes, only the measurement changes. Data files
    land in the repo root (``COVERAGE_FILE``) so ``coverage combine``
    can merge them afterwards.
    """
    full_env = dict(os.environ)
    if env:
        full_env.update(env)
    if full_env.get("TICKETFORGE_COVERAGE") == "1":
        full_env["COVERAGE_FILE"] = os.path.join(REPO_ROOT, ".coverage")
        cmd = [sys.executable, "-m", "coverage", "run", "--parallel-mode",
               "--source=ticketforge", "-m", module] + list(args)
    else:
        cmd = [sys.executable, "-m", module] + list(args)
    return subprocess.run(
        cmd,
        cwd=cwd or REPO_ROOT,
        capture_output=True,
        text=True,
        timeout=timeout,
        env=full_env,
        check=False,
    )


def write(path, content):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(content)
    return path


def read_json(path):
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


CALC_PY = '''"""Tiny calculator."""

def add(a, b):
    return a + b


def greet(name):
    return "Hello, " + name + "!"
'''

TEST_CALC_PY = '''"""Tests for calc."""

import unittest

from calc import add, greet


class TestCalc(unittest.TestCase):
    def test_add(self):
        self.assertEqual(add(2, 3), 5)

    def test_greet(self):
        self.assertEqual(greet("Ada"), "Hello, Ada!")
'''


def make_ticket(directory, ticket_id="TF-TEST-001",
                title="Add average helper to calculator",
                change_type="add-function", target_file="calc.py",
                function_name="average",
                function_body=None,
                smoke_call="average([2, 4])", smoke_expected="3.0",
                criteria=None,
                body="Add an `average(values)` helper to the calculator module."):
    """Write a well-formed ticket.md (front-matter + body) and return its path.

    Extra front-matter fields are emitted only when given, so callers can
    build tickets for the other change classes (add-cli-flag,
    add-validation) or deliberately invalid ones.
    """
    if function_body is None:
        function_body = (
            "def average(values):\n"
            '    """Return the mean of values."""\n'
            "    return sum(values) / len(values)"
        )
    criteria = criteria or [
        "average([2, 4]) returns 3.0",
        "existing tests still pass",
    ]
    lines = [
        "---",
        "id: " + ticket_id,
        "title: " + title,
        "change_type: " + change_type,
        "target_file: " + target_file,
        "function_name: " + function_name,
        "function_body: |",
    ]
    lines += ["  " + line for line in function_body.splitlines()]
    lines += [
        "smoke_call: " + smoke_call,
        "smoke_expected: " + smoke_expected,
        "acceptance_criteria:",
    ]
    lines += ['  - "' + c + '"' for c in criteria]
    lines += ["---", "", body, ""]
    path = os.path.join(directory, "ticket.md")
    return write(path, "\n".join(lines))


def make_target(directory, files=None):
    """Write a tiny flat target app: ``calc.py`` + covering tests.

    Flat layout (module at the target root) is what the change engine
    and testgen assume: ``target_file: calc.py`` and generated tests
    that ``import calc``.
    Returns the target directory path.
    """
    files = files if files is not None else {
        "calc.py": CALC_PY,
        "tests/__init__.py": "",
        "tests/test_calc.py": TEST_CALC_PY,
    }
    for rel, content in files.items():
        write(os.path.join(directory, rel), content)
    return directory


def copy_demo_app(directory):
    """Copy the repo's demo app (ledger) into a fresh dir; return its path."""
    dest = os.path.join(directory, "demo-app")
    shutil.copytree(DEMO_APP, dest)
    stale = os.path.join(dest, "ledger.json")
    if os.path.exists(stale):
        os.remove(stale)
    return dest


def make_review(directory, findings, name="review.json", ticket=None):
    """Write a review.json with the contract schema and return its path.

    Includes the ``summary`` block the real reviewer emits, since
    ``resolve`` reads it.
    """
    data = {
        "findings": findings,
        "summary": {
            "high": sum(1 for f in findings if f["severity"] == "High"),
            "medium": sum(1 for f in findings if f["severity"] == "Medium"),
            "low": sum(1 for f in findings if f["severity"] == "Low"),
            "open_valid_high_medium": sum(
                1 for f in findings
                if f["valid"] and f["severity"] in ("High", "Medium")),
        },
    }
    if ticket is not None:
        data["ticket"] = ticket
    path = os.path.join(directory, name)
    write(path, json.dumps(data, indent=2))
    return path


def finding(severity, file="calc.py", line=1, message="issue",
            valid=True, **extra):
    item = {
        "severity": severity,
        "file": file,
        "line": line,
        "message": message,
        "valid": valid,
    }
    item.update(extra)
    return item


def make_git_repo(directory, files=None, remote=None):
    """Create a git repo from the flat calc fixture (or given files).

    Commits everything as the initial commit. When ``remote`` is given
    (e.g. a fake ``https://github.com/...`` URL), it is added as
    ``origin`` without any network use. Returns the repo path.
    """
    target = make_target(directory, files)
    def _git(*args):
        proc = subprocess.run(
            ["git", "-C", target, *args],
            capture_output=True, text=True, timeout=60, check=False)
        assert proc.returncode == 0, f"git {args} failed: {proc.stderr}"
        return proc
    _git("init", "-q")
    _git("config", "user.email", "test@ticketforge.local")
    _git("config", "user.name", "TicketForge Test")
    _git("add", "-A")
    _git("commit", "-q", "-m", "initial commit")
    if remote:
        _git("remote", "add", "origin", remote)
    return target


def tmpdir(testcase):
    """Create a TemporaryDirectory registered for cleanup on the test case."""
    tmp = tempfile.TemporaryDirectory()
    testcase.addCleanup(tmp.cleanup)
    return tmp.name


def assert_json_file(testcase, path):
    testcase.assertTrue(os.path.isfile(path), f"expected JSON file: {path}")
    return read_json(path)
