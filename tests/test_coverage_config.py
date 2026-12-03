"""Tests for the coverage configuration itself.

The gate's coverage floor must measure the shipped package only. An
unrestricted `coverage run` counts executed test files too, so the
aggregate can pass 0.80 while a module under ``ticketforge/`` stays
uncovered (Qodo PR#3 finding 1). ``pyproject.toml`` now carries
``[tool.coverage.run] source`` / ``parallel``, and these tests pin both
the configuration and its observable effect on ``coverage report``.

The suite is stdlib ``unittest``; pytest only discovers it.
"""

import importlib.util
import os
import subprocess
import sys
import tempfile
import tomllib
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import helpers

# One fast module is enough to prove the scoping: executing it puts
# `tests/*.py` into the measurement, which is exactly what the gate
# must not count.
MEASURED_MODULE = "tests/test_plan.py"


def _pyproject():
    with open(os.path.join(helpers.REPO_ROOT, "pyproject.toml"), "rb") as fh:
        return tomllib.load(fh)


@unittest.skipUnless(
    importlib.util.find_spec("coverage") is not None
    and importlib.util.find_spec("pytest") is not None,
    "coverage and pytest are not installed in this environment")
class TestCoverageScopePr4(unittest.TestCase):
    """Qodo PR#3 finding 1: `coverage report` must cover the package only."""

    @staticmethod
    def _coverage_files_in_repo():
        return sorted(n for n in os.listdir(helpers.REPO_ROOT)
                      if n.startswith(".coverage"))

    def test_pyproject_scopes_coverage_to_the_package_pr4_finding_1(self):
        cfg = _pyproject().get("tool", {}).get("coverage", {}).get("run", {})
        self.assertEqual(
            cfg.get("source"), ["ticketforge"],
            "coverage must be scoped to the shipped package, not the whole tree")
        self.assertTrue(
            cfg.get("parallel"),
            "parallel mode is required for the CLI subprocess measurements to combine")

    def test_coverage_report_is_package_only_pr4_finding_1(self):
        # A real measurement: with `source = ["ticketforge"]` the report lists
        # package modules only, and the total is a real non-zero number. The
        # data files live in a temp dir so the repo stays clean.
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        before = self._coverage_files_in_repo()
        env = dict(os.environ,
                   COVERAGE_FILE=os.path.join(tmp.name, ".coverage"),
                   # helpers.run_cli() re-points COVERAGE_FILE at the repo
                   # root so a suite-wide `coverage combine` can merge the
                   # CLI measurements; keep that behaviour out of THIS test
                   # so the only data files it writes are the ones below.
                   TICKETFORGE_COVERAGE="0")
        common = [sys.executable, "-m", "coverage"]
        # (1) import the package so shipped code is really measured;
        # (2) execute a test module, which is what used to inflate the
        # aggregate by putting tests/*.py into the same report.
        for argv in (
            ["run", "--parallel-mode", "-m", "ticketforge", "--version"],
            ["run", "--parallel-mode", "-m", "pytest", MEASURED_MODULE, "-q"],
        ):
            run = subprocess.run(common + argv, cwd=helpers.REPO_ROOT, env=env,
                                 capture_output=True, text=True, timeout=300,
                                 check=False)
            self.assertEqual(run.returncode, 0, f"{argv}: {run.stderr}")
        subprocess.run(common + ["combine"], cwd=helpers.REPO_ROOT, env=env,
                       capture_output=True, text=True, timeout=120, check=False)
        report = subprocess.run(common + ["report"], cwd=helpers.REPO_ROOT,
                                env=env, capture_output=True, text=True,
                                timeout=120, check=False)
        self.assertEqual(report.returncode, 0, report.stderr)
        rows = []
        for line in report.stdout.splitlines():
            parts = line.split()
            if not parts or parts[0] == "Name" or set(parts[0]) == {"-"}:
                continue  # header / separator
            rows.append(parts)
        self.assertTrue(rows, f"coverage report is empty:\n{report.stdout}")
        names = [row[0] for row in rows]
        self.assertIn("TOTAL", names, report.stdout)
        outside = [n for n in names
                   if n != "TOTAL" and not n.startswith("ticketforge/")]
        self.assertEqual(
            outside, [],
            "coverage report must cover ticketforge/ only — the gate floor "
            f"would otherwise be inflated by: {outside}")
        percent = int(next(r for r in rows if r[0] == "TOTAL")[-1].rstrip("%"))
        self.assertGreater(percent, 0, "the measured modules were never imported")
        self.assertLessEqual(percent, 100)
        self.assertEqual(self._coverage_files_in_repo(), before,
                         "coverage data files leaked into the repo")


if __name__ == "__main__":
    unittest.main()
