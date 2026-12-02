"""Stage 10 -- monitor: synthetic checks that the delivery holds after the run.

The checks are deliberately shallow and local: they never talk to the network
and never depend on a GitHub token.  They answer one question -- "is the
delivered working directory still coherent?" -- by

* checking that every artifact of the pipeline exists;
* importing the package in a child process;
* answering ``python -m ticketforge --help``;
* running the generated test suite;
* re-reading the persisted quality gate verdict;
* compiling every Python file of the sandbox and of the generated tests.
"""

from __future__ import annotations

import py_compile
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Sequence

from ticketforge.common import Journal, run_command, utc_now, write_json
from ticketforge.testgen import run_tests

#: Root of the installed project (the directory that holds the package).
PROJECT_ROOT: Path = Path(__file__).resolve().parents[1]

#: Artifacts every pipeline run has to leave behind.
EXPECTED_ARTIFACTS: tuple[str, ...] = (
    "ticket.json",
    "investigation.json",
    "plan.json",
    "changes.json",
    "test_results.json",
    "review.json",
    "gate.json",
    "pr.md",
)

#: Artifacts only produced by the full pipeline (not by single stage commands).
PIPELINE_ARTIFACTS: tuple[str, ...] = ("pipeline_report.json",)


@dataclass(slots=True)
class MonitorCheck:
    """One synthetic check."""

    name: str
    passed: bool
    detail: str

    def to_dict(self) -> dict[str, Any]:
        """Return a JSON-serialisable representation."""
        return {"name": self.name, "passed": self.passed, "detail": self.detail}


def _compile_ok(path: Path) -> str:
    """Compile one file and return an empty string on success."""
    with tempfile.TemporaryDirectory(prefix="ticketforge-monitor-") as tmp:
        target = Path(tmp) / (path.stem + ".pyc")
        try:
            py_compile.compile(str(path), doraise=True, cfile=str(target))
        except py_compile.PyCompileError as exc:
            return str(exc).splitlines()[-1] if str(exc).splitlines() else "does not compile"
    return ""


def check_artifacts(workdir: Path, *, include_pipeline: bool = False) -> MonitorCheck:
    """Check that the expected artifacts of a run are present."""
    names = list(EXPECTED_ARTIFACTS) + (list(PIPELINE_ARTIFACTS) if include_pipeline else [])
    missing = [name for name in names if not (Path(workdir) / name).exists()]
    return MonitorCheck(
        name="artifacts_present",
        passed=not missing,
        detail="every expected artifact is present"
        if not missing
        else f"missing artifact(s): {', '.join(missing)}",
    )


def check_package_imports() -> MonitorCheck:
    """Check that ``import ticketforge`` works in a fresh interpreter."""
    result = run_command(
        [sys.executable, "-c", "import ticketforge; print(ticketforge.__version__)"],
        cwd=PROJECT_ROOT,
        timeout=60.0,
    )
    passed = result.returncode == 0 and result.stdout.strip() != ""
    return MonitorCheck(
        name="package_imports",
        passed=passed,
        detail=f"import ticketforge -> {result.stdout.strip()!r}"
        if passed
        else f"import failed ({result.stderr.strip()[:200]})",
    )


def check_cli_help() -> MonitorCheck:
    """Check that ``python -m ticketforge --help`` answers."""
    result = run_command([sys.executable, "-m", "ticketforge", "--help"], cwd=PROJECT_ROOT, timeout=60.0)
    passed = result.returncode == 0 and "usage" in result.stdout.lower()
    return MonitorCheck(
        name="cli_help",
        passed=passed,
        detail="`python -m ticketforge --help` answered in {:.2f}s".format(result.duration_s)
        if passed
        else f"the CLI did not answer correctly ({result.stderr.strip()[:200]})",
    )


def check_tests_pass(workdir: Path, *, repo_subdir: str = "repo", test_subdir: str = "tests") -> MonitorCheck:
    """Run the generated suite and report its outcome."""
    results = run_tests(workdir, repo_subdir=repo_subdir, test_subdir=test_subdir)
    if results.total == 0:
        return MonitorCheck(name="tests_pass", passed=True, detail="no generated test to run")
    passed = results.failures == 0 and results.errors == 0
    return MonitorCheck(
        name="tests_pass",
        passed=passed,
        detail=f"{results.passed}/{results.total} test(s) passed"
        if passed
        else f"{results.failures + results.errors} of {results.total} test(s) failed: "
        + ", ".join(list(results.failed_names) + list(results.error_names)),
    )


def check_gate_verdict(workdir: Path) -> MonitorCheck:
    """Read the persisted gate verdict."""
    target = Path(workdir) / "gate.json"
    if not target.exists():
        return MonitorCheck(name="gate_verdict", passed=False, detail="gate.json is missing")
    from ticketforge.common import read_json

    try:
        payload = read_json(target)
    except Exception as exc:  # noqa: BLE001 - reported as a failed check
        return MonitorCheck(name="gate_verdict", passed=False, detail=f"gate.json is unreadable: {exc}")
    verdict = str(payload.get("verdict", ""))
    return MonitorCheck(
        name="gate_verdict",
        passed=verdict == "PASS",
        detail=f"gate.json reports {verdict} (score {payload.get('score')})",
    )


def check_sandbox_compiles(workdir: Path, *, subdirs: Sequence[str] = ("repo", "tests")) -> MonitorCheck:
    """Compile every Python file of the sandbox and of the tests."""
    blocked = {"__pycache__", ".git", ".venv"}
    problems: list[str] = []
    scanned = 0
    for sub in subdirs:
        base = Path(workdir) / sub
        if not base.is_dir():
            continue
        for path in sorted(base.rglob("*.py")):
            if any(part in blocked for part in path.parts):
                continue
            scanned += 1
            error = _compile_ok(path)
            if error:
                problems.append(f"{path.relative_to(workdir)}: {error}")
    return MonitorCheck(
        name="sandbox_compiles",
        passed=not problems,
        detail=f"{scanned} file(s) compile"
        if not problems
        else f"{len(problems)} file(s) do not compile: " + "; ".join(problems[:3]),
    )


def check_journal(workdir: Path) -> MonitorCheck:
    """Check that the JSONL journal recorded the run."""
    target = Path(workdir) / "journal.jsonl"
    if not target.exists():
        return MonitorCheck(name="journal_written", passed=False, detail="journal.jsonl is missing")
    lines = [line for line in target.read_text(encoding="utf-8").splitlines() if line.strip()]
    return MonitorCheck(
        name="journal_written",
        passed=bool(lines),
        detail=f"{len(lines)} journal record(s)",
    )


def synthetic_checks(workdir: Path, *, include_pipeline: bool = False) -> list[MonitorCheck]:
    """Run every synthetic check of a working directory."""
    workdir = Path(workdir)
    checks = [
        check_artifacts(workdir, include_pipeline=include_pipeline),
        check_package_imports(),
        check_cli_help(),
        check_sandbox_compiles(workdir),
        check_tests_pass(workdir),
        check_gate_verdict(workdir),
        check_journal(workdir),
    ]
    return checks


def monitor_markdown(checks: Sequence[MonitorCheck]) -> str:
    """Render the monitor report as Markdown."""
    failed = [check for check in checks if not check.passed]
    lines = [
        "# Synthetic monitoring",
        "",
        f"- Generated: {utc_now()}",
        f"- Checks: {len(checks) - len(failed)} passed, {len(failed)} failed",
        "",
        "| Check | Result | Detail |",
        "| --- | --- | --- |",
    ]
    for check in checks:
        lines.append(f"| `{check.name}` | {'pass' if check.passed else 'FAIL'} | {check.detail} |")
    lines.append("")
    return "\n".join(lines)


def save_monitor_report(checks: Sequence[MonitorCheck], workdir: Path) -> Path:
    """Write ``monitor.json`` and ``monitor.md`` into ``workdir``."""
    base = Path(workdir)
    base.mkdir(parents=True, exist_ok=True)
    payload = {
        "created_at": utc_now(),
        "total": len(checks),
        "failed": sum(1 for check in checks if not check.passed),
        "checks": [check.to_dict() for check in checks],
    }
    json_path = write_json(base / "monitor.json", payload)
    (base / "monitor.md").write_text(monitor_markdown(checks), encoding="utf-8")
    return json_path


def monitor_workdir(
    workdir: Path,
    *,
    include_pipeline: bool = False,
    journal: Journal | None = None,
) -> list[MonitorCheck]:
    """Run the synthetic checks, persist the report and return the checks."""
    checks = synthetic_checks(workdir, include_pipeline=include_pipeline)
    artifact = save_monitor_report(checks, workdir)
    if journal is not None:
        journal.log(
            "monitor",
            failed=[check.name for check in checks if not check.passed],
            artifact=str(artifact),
        )
    return checks