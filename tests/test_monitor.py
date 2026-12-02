"""Tests for :mod:`ticketforge.monitor`: the synthetic delivery checks."""

from __future__ import annotations

import unittest
from pathlib import Path

from tests import TicketForgeTestCase

from ticketforge.common import Journal
from ticketforge.gate import evaluate
from ticketforge.implement import snapshot_repo
from ticketforge.monitor import (
    EXPECTED_ARTIFACTS,
    PIPELINE_ARTIFACTS,
    MonitorCheck,
    check_artifacts,
    check_cli_help,
    check_gate_verdict,
    check_journal,
    check_package_imports,
    check_sandbox_compiles,
    check_tests_pass,
    monitor_markdown,
    monitor_workdir,
    save_monitor_report,
    synthetic_checks,
)
from ticketforge.review import Review
from ticketforge.run import execute_pipeline

TICKETS = Path(__file__).resolve().parents[1] / "examples" / "tickets"
DEMO_APP = Path(__file__).resolve().parents[1] / "demo_app"


class CheckTests(TicketForgeTestCase):
    """Each synthetic check on its own."""

    def test_artifacts_of_an_empty_workdir_are_reported_missing(self) -> None:
        check = check_artifacts(self.workdir)
        self.assertFalse(check.passed)
        self.assertEqual(check.name, "artifacts_present")
        for name in EXPECTED_ARTIFACTS:
            self.assertIn(name, check.detail)

    def test_artifacts_of_a_full_run_are_all_present(self) -> None:
        execute_pipeline(TICKETS / "001-bug-login.json", self.workdir, DEMO_APP)
        check = check_artifacts(self.workdir, include_pipeline=True)
        self.assertTrue(check.passed)
        self.assertEqual(check.detail, "every expected artifact is present")
        self.assertIn("pipeline_report.json", PIPELINE_ARTIFACTS)

    def test_the_pipeline_artifact_is_optional(self) -> None:
        check = check_artifacts(self.workdir, include_pipeline=False)
        self.assertNotIn("pipeline_report.json", check.detail)

    def test_the_package_imports_in_a_fresh_interpreter(self) -> None:
        check = check_package_imports()
        self.assertTrue(check.passed)
        self.assertIn("0.1.0", check.detail)

    def test_the_cli_answers_help(self) -> None:
        check = check_cli_help()
        self.assertTrue(check.passed)
        self.assertIn("--help", check.detail)

    def test_a_missing_gate_is_reported(self) -> None:
        check = check_gate_verdict(self.workdir)
        self.assertFalse(check.passed)
        self.assertIn("gate.json is missing", check.detail)

    def test_a_passing_gate_is_reported(self) -> None:
        verdict = evaluate(type("T", (), {"id": "001"})())
        from ticketforge.gate import save_gate

        save_gate(verdict, self.workdir)
        check = check_gate_verdict(self.workdir)
        self.assertTrue(check.passed)
        self.assertIn("PASS", check.detail)

    def test_a_refusing_gate_is_reported(self) -> None:
        from ticketforge.gate import save_gate

        review = Review(
            ticket_id="001", findings=[], files_scanned=["a.py"], summary="s",
            counts={"error": 1, "warning": 0, "info": 0},
        )
        save_gate(evaluate(type("T", (), {"id": "001"})(), None, review, None, None), self.workdir)
        check = check_gate_verdict(self.workdir)
        self.assertFalse(check.passed)
        self.assertIn("FAIL", check.detail)

    def test_an_unreadable_gate_is_reported(self) -> None:
        (self.workdir).mkdir(parents=True, exist_ok=True)
        (self.workdir / "gate.json").write_text("{ not json", encoding="utf-8")
        check = check_gate_verdict(self.workdir)
        self.assertFalse(check.passed)
        self.assertIn("unreadable", check.detail)

    def test_a_missing_journal_is_reported(self) -> None:
        check = check_journal(self.workdir)
        self.assertFalse(check.passed)
        self.assertIn("journal.jsonl is missing", check.detail)

    def test_a_written_journal_is_reported(self) -> None:
        journal = Journal(self.workdir / "journal.jsonl")
        journal.log("probe")
        check = check_journal(self.workdir)
        self.assertTrue(check.passed)
        self.assertIn("1 journal record", check.detail)

    def test_an_empty_journal_is_reported_as_a_failure(self) -> None:
        self.workdir.mkdir(parents=True, exist_ok=True)
        (self.workdir / "journal.jsonl").write_text("", encoding="utf-8")
        self.assertFalse(check_journal(self.workdir).passed)

    def test_a_broken_sandbox_file_is_reported(self) -> None:
        self.make_repo({"broken.py": "def f(:\n    pass\n"})
        snapshot_repo(self.root / "repo-src", self.workdir)
        check = check_sandbox_compiles(self.workdir)
        self.assertFalse(check.passed)
        self.assertIn("do not compile", check.detail)

    def test_a_clean_sandbox_compiles(self) -> None:
        self.make_repo({"todo.py": "def f() -> int:\n    return 1\n"})
        snapshot_repo(self.root / "repo-src", self.workdir)
        check = check_sandbox_compiles(self.workdir)
        self.assertTrue(check.passed)
        self.assertIn("1 file(s) compile", check.detail)

    def test_a_workdir_without_generated_tests_passes(self) -> None:
        check = check_tests_pass(self.workdir)
        self.assertTrue(check.passed)
        self.assertIn("no generated test", check.detail)

    def test_a_failing_generated_test_is_reported(self) -> None:
        test_dir = self.workdir / "tests"
        test_dir.mkdir(parents=True)
        (test_dir / "test_failing.py").write_text(
            "import unittest\n\n\nclass TestFailing(unittest.TestCase):\n"
            "    def test_always_fails(self) -> None:\n        self.assertTrue(False)\n",
            encoding="utf-8",
        )
        check = check_tests_pass(self.workdir)
        self.assertFalse(check.passed)
        self.assertIn("test_always_fails", check.detail)

    def test_a_passing_generated_suite_is_reported(self) -> None:
        test_dir = self.workdir / "tests"
        test_dir.mkdir(parents=True)
        (test_dir / "test_passing.py").write_text(
            "import unittest\n\n\nclass TestPassing(unittest.TestCase):\n"
            "    def test_ok(self) -> None:\n        self.assertTrue(True)\n",
            encoding="utf-8",
        )
        check = check_tests_pass(self.workdir)
        self.assertTrue(check.passed)
        self.assertIn("1/1 test(s) passed", check.detail)


class SyntheticChecksTests(TicketForgeTestCase):
    """:func:`synthetic_checks` and the persisted report."""

    def test_a_full_delivery_passes_every_check(self) -> None:
        execute_pipeline(TICKETS / "001-bug-login.json", self.workdir, DEMO_APP)
        checks = synthetic_checks(self.workdir, include_pipeline=True)
        self.assertEqual(len(checks), 7)
        self.assertTrue(all(check.passed for check in checks), [c.name for c in checks if not c.passed])
        self.assertEqual(
            [check.name for check in checks],
            [
                "artifacts_present",
                "package_imports",
                "cli_help",
                "sandbox_compiles",
                "tests_pass",
                "gate_verdict",
                "journal_written",
            ],
        )

    def test_an_empty_workdir_fails_the_delivery_checks_only(self) -> None:
        checks = synthetic_checks(self.workdir)
        failed = {check.name for check in checks if not check.passed}
        self.assertEqual(failed, {"artifacts_present", "gate_verdict", "journal_written"})

    def test_monitor_workdir_persists_the_report(self) -> None:
        execute_pipeline(TICKETS / "001-bug-login.json", self.workdir, DEMO_APP)
        journal = Journal(self.workdir / "journal.jsonl")
        checks = monitor_workdir(self.workdir, include_pipeline=True, journal=journal)
        self.assertTrue((self.workdir / "monitor.json").is_file())
        self.assertTrue((self.workdir / "monitor.md").is_file())
        self.assertTrue(all(check.passed for check in checks))
        events = [line for line in (self.workdir / "journal.jsonl").read_text().splitlines() if '"monitor"' in line]
        self.assertTrue(events)

    def test_the_markdown_report_counts_the_failures(self) -> None:
        markdown = monitor_markdown(
            [MonitorCheck(name="a", passed=True, detail="ok"), MonitorCheck(name="b", passed=False, detail="ko")]
        )
        self.assertIn("# Synthetic monitoring", markdown)
        self.assertIn("Checks: 1 passed, 1 failed", markdown)
        self.assertIn("| `a` | pass | ok |", markdown)
        self.assertIn("| `b` | FAIL | ko |", markdown)

    def test_the_report_payload_counts_the_failures(self) -> None:
        report = save_monitor_report(
            [MonitorCheck(name="a", passed=True, detail="ok"), MonitorCheck(name="b", passed=False, detail="ko")],
            self.workdir,
        )
        payload = __import__("json").loads(report.read_text(encoding="utf-8"))
        self.assertEqual(payload["total"], 2)
        self.assertEqual(payload["failed"], 1)
        self.assertTrue(payload["created_at"].endswith("Z"))

    def test_monitor_check_serialises(self) -> None:
        check = MonitorCheck(name="n", passed=False, detail="d")
        self.assertEqual(check.to_dict(), {"name": "n", "passed": False, "detail": "d"})


if __name__ == "__main__":  # pragma: no cover
    unittest.main()