"""Tests for :mod:`ticketforge.run`: the ten stage orchestrator."""

from __future__ import annotations

import json
import unittest
from pathlib import Path

from tests import DEMO_APP, TicketForgeTestCase, run_cli_capture

from ticketforge.common import (
    EXIT_ERROR,
    EXIT_GATE_REFUSED,
    EXIT_OK,
    Ticket,
)
from ticketforge.run import (
    STAGE_NAMES,
    PipelineReport,
    execute_pipeline,
    pipeline_markdown,
    resolve_ticket_source,
    run_pipeline,
)

TICKETS = Path(__file__).resolve().parents[1] / "examples" / "tickets"
TICKET_001 = TICKETS / "001-bug-login.json"
TICKET_002 = TICKETS / "002-feature-export.json"
TICKET_003 = TICKETS / "003-docs-readme.json"


class StageOrderTests(TicketForgeTestCase):
    """The pipeline chains the ten stages in order."""

    def test_stage_names_match_the_documented_arc(self) -> None:
        self.assertEqual(
            list(STAGE_NAMES),
            [
                "intake",
                "investigate",
                "plan",
                "implement",
                "testgen",
                "review",
                "gate",
                "pr",
                "resolve",
                "monitor",
            ],
        )
        self.assertEqual(len(STAGE_NAMES), 10)


class FullRunTests(TicketForgeTestCase):
    """A complete run of the factory on the demo ticket."""

    def run_001(self) -> PipelineReport:
        return execute_pipeline(TICKET_001, self.workdir, DEMO_APP)

    def test_the_run_succeeds(self) -> None:
        report = self.run_001()
        self.assertEqual(report.exit_code, EXIT_OK)
        self.assertEqual(report.gate_verdict, "PASS")
        self.assertGreaterEqual(report.gate_score, 80.0)
        self.assertEqual(report.ticket_id, "001")
        self.assertEqual(len(report.steps), 10)
        self.assertTrue(report.finished_at.endswith("Z"))
        self.assertGreater(report.duration_s, 0.0)

    def test_every_stage_is_recorded(self) -> None:
        report = self.run_001()
        self.assertEqual([step.name for step in report.steps], list(STAGE_NAMES))
        for step in report.steps:
            self.assertIn(step.status, ("ok", "skipped", "refused", "error"))
            self.assertGreaterEqual(step.duration_s, 0.0)

    def test_the_resolve_loop_is_skipped_when_the_gate_passes(self) -> None:
        report = self.run_001()
        resolve_step = next(step for step in report.steps if step.name == "resolve")
        self.assertEqual(resolve_step.status, "skipped")
        self.assertIn("not needed", resolve_step.detail)
        self.assertEqual(report.attempts_used, 0)

    def test_the_artifacts_of_every_stage_are_written(self) -> None:
        self.run_001()
        for name in (
            "ticket.json",
            "investigation.json",
            "investigation.md",
            "plan.json",
            "plan.md",
            "changes.json",
            "test_results.json",
            "review.json",
            "review.md",
            "qodo_handoff.md",
            "gate.json",
            "gate.md",
            "pr.md",
            "monitor.json",
            "monitor.md",
            "pipeline_report.json",
            "pipeline_report.md",
            "journal.jsonl",
        ):
            self.assertTrue((self.workdir / name).is_file(), f"missing artifact {name}")

    def test_the_generated_tests_live_in_the_sandbox(self) -> None:
        self.run_001()
        self.assertTrue((self.workdir / "tests" / "test_todo.py").is_file())
        results = json.loads((self.workdir / "test_results.json").read_text(encoding="utf-8"))
        self.assertGreaterEqual(results["total"], 5)
        self.assertEqual(results["failures"], 0)

    def test_the_sandbox_holds_the_repaired_code(self) -> None:
        self.run_001()
        todo = (self.workdir / "repo" / "todo.py").read_text(encoding="utf-8")
        self.assertIn('str(task["id"]) == str(task_id)', todo)
        self.assertNotIn("FIXME", todo)

    def test_the_original_repository_is_never_modified(self) -> None:
        before = (DEMO_APP / "todo.py").read_text(encoding="utf-8")
        self.run_001()
        self.assertEqual((DEMO_APP / "todo.py").read_text(encoding="utf-8"), before)
        self.assertFalse((DEMO_APP / "export.py").exists())

    def test_the_pipeline_report_is_valid_json(self) -> None:
        report = self.run_001()
        payload = json.loads((self.workdir / "pipeline_report.json").read_text(encoding="utf-8"))
        self.assertEqual(payload["exit_code"], EXIT_OK)
        self.assertEqual(len(payload["stages"]), 10)
        self.assertEqual(payload["ticket_id"], report.ticket_id)

    def test_the_report_round_trips_through_its_dict(self) -> None:
        report = self.run_001()
        payload = report.to_dict()
        self.assertEqual(payload["gate_verdict"], "PASS")
        self.assertIn("stages", payload)
        self.assertIsInstance(payload["stages"], list)

    def test_the_markdown_report_holds_the_stages(self) -> None:
        markdown = pipeline_markdown(self.run_001())
        self.assertIn("# TicketForge pipeline report", markdown)
        self.assertIn("| Stage | Status | Duration | Detail |", markdown)
        self.assertIn("| monitor | ok |", markdown)

    def test_run_pipeline_returns_the_exit_code(self) -> None:
        self.assertEqual(run_pipeline(TICKET_001, self.workdir, DEMO_APP), EXIT_OK)

    def test_a_feature_ticket_run_also_succeeds(self) -> None:
        report = execute_pipeline(TICKET_002, self.workdir, DEMO_APP)
        self.assertEqual(report.exit_code, EXIT_OK)
        self.assertTrue((self.workdir / "repo" / "export.py").is_file())
        self.assertIn("export", (self.workdir / "pr.md").read_text(encoding="utf-8"))

    def test_a_docs_ticket_run_succeeds(self) -> None:
        report = execute_pipeline(TICKET_003, self.workdir, DEMO_APP)
        self.assertEqual(report.exit_code, EXIT_OK)
        readme = (self.workdir / "repo" / "README.md").read_text(encoding="utf-8")
        self.assertIn("## Command line", readme)


class FailureTests(TicketForgeTestCase):
    """The three error outcomes of the orchestrator."""

    def test_an_invalid_ticket_returns_one(self) -> None:
        report = execute_pipeline({"id": "X", "title": "", "body": "short", "labels": []}, self.workdir, DEMO_APP)
        self.assertEqual(report.exit_code, EXIT_ERROR)
        self.assertEqual(len(report.steps), 1)
        self.assertEqual(report.steps[0].status, "error")
        self.assertIn("IntakeError", report.steps[0].detail)

    def test_a_missing_ticket_file_returns_one(self) -> None:
        report = execute_pipeline(self.root / "absent.json", self.workdir, DEMO_APP)
        self.assertEqual(report.exit_code, EXIT_ERROR)
        self.assertTrue((self.workdir / "pipeline_report.json").is_file())

    def test_a_missing_repository_returns_one(self) -> None:
        report = execute_pipeline(TICKET_001, self.workdir)
        self.assertEqual(report.exit_code, EXIT_ERROR)
        investigate = next(step for step in report.steps if step.name == "investigate")
        self.assertEqual(investigate.status, "skipped")
        self.assertIn("--repo", investigate.detail)

    def test_an_absent_repository_directory_returns_one(self) -> None:
        report = execute_pipeline(TICKET_001, self.workdir, self.root / "absent")
        self.assertEqual(report.exit_code, EXIT_ERROR)
        self.assertEqual(report.steps[1].status, "error")

    def test_a_refused_gate_returns_three(self) -> None:
        # A permanent error finding (a file that does not compile) can never be
        # auto-remediated: the gate refuses the change for good.
        self.make_repo({"broken.py": "def f(:\n    pass\n"})
        report = execute_pipeline(TICKET_003, self.workdir, self.root / "repo-src")
        self.assertEqual(report.exit_code, EXIT_GATE_REFUSED)
        self.assertEqual(report.gate_verdict, "FAIL")
        gate_step = next(step for step in report.steps if step.name == "gate")
        self.assertEqual(gate_step.status, "refused")
        self.assertIn("no_error_findings", gate_step.detail)

    def test_the_resolve_loop_is_recorded_when_the_gate_fails(self) -> None:
        self.make_repo({"broken.py": "def f(:\n    pass\n", "ws.py": "x = 1   \n"})
        report = execute_pipeline(TICKET_003, self.workdir, self.root / "repo-src")
        resolve_step = next(step for step in report.steps if step.name == "resolve")
        self.assertEqual(resolve_step.status, "refused")
        self.assertGreaterEqual(report.attempts_used, 1)
        self.assertTrue((self.workdir / "resolve.json").is_file())
        payload = json.loads((self.workdir / "resolve.json").read_text(encoding="utf-8"))
        self.assertLessEqual(payload["attempts_used"], 3)

    def test_a_broken_delivery_returns_one(self) -> None:
        self.make_repo({"todo.py": "x = 1\n"})
        self.run_ok = execute_pipeline(TICKET_003, self.workdir, self.root / "repo-src")
        # The run itself is complete: the delivery holds at the end of the run.
        self.assertEqual(self.run_ok.exit_code, EXIT_OK)
        self.assertTrue((self.workdir / "pr.md").is_file())
        # Break the delivery afterwards: the monitor must notice the incomplete
        # delivery and refuse to report success (exit code 1).
        (self.workdir / "pr.md").unlink()
        code, out = run_cli_capture(["monitor", "--workdir", str(self.workdir), "--json"])
        self.assertEqual(code, EXIT_ERROR)
        payload = json.loads(out)
        failed = [check["name"] for check in payload["checks"] if not check["passed"]]
        self.assertIn("artifacts_present", failed)
        detail = next(check["detail"] for check in payload["checks"] if check["name"] == "artifacts_present")
        self.assertIn("pr.md", detail)


class ResolveTicketSourceTests(TicketForgeTestCase):
    """:func:`resolve_ticket_source` accepts every documented source."""

    def test_a_file_path(self) -> None:
        ticket = resolve_ticket_source(str(TICKET_001))
        self.assertEqual(ticket.id, "001")

    def test_a_path_object(self) -> None:
        self.assertEqual(resolve_ticket_source(TICKET_002).kind, "feature")

    def test_a_mapping(self) -> None:
        ticket = resolve_ticket_source(
            {"id": "7", "title": "T", "body": "A body long enough to be valid.", "labels": ["bug"]}
        )
        self.assertEqual(ticket.id, "7")

    def test_inline_markdown(self) -> None:
        ticket = resolve_ticket_source("# Fix it\n\n- labels: bug\n\nThe thing is broken and needs a repair.\n")
        self.assertEqual(ticket.kind, "bug")

    def test_a_ticket_object_is_returned_as_is(self) -> None:
        original = Ticket(id="9", title="T", body="B", labels=["docs"])
        self.assertIs(resolve_ticket_source(original), original)

    def test_invalid_text_raises(self) -> None:
        from ticketforge.intake import IntakeError

        with self.assertRaises(IntakeError):
            resolve_ticket_source("not a ticket at all")


if __name__ == "__main__":  # pragma: no cover
    unittest.main()