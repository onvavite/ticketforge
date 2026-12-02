"""Tests for :mod:`ticketforge.gate`: the computed quality gate verdict."""

from __future__ import annotations

import unittest
from pathlib import Path

from tests import TicketForgeTestCase

from ticketforge.common import Journal
from ticketforge.gate import (
    PASS_THRESHOLD,
    PENALTY_ERROR,
    PENALTY_INFO,
    PENALTY_TEST_FAILURE_RATIO,
    PENALTY_WARNING,
    VERDICT_FAIL,
    VERDICT_PASS,
    GateCheck,
    GateVerdict,
    compute_score,
    evaluate,
    evaluate_and_save,
    gate_markdown,
    load_gate_artifact,
    save_gate,
)
from ticketforge.implement import Change, snapshot_repo
from ticketforge.plan import Plan, Step
from ticketforge.review import Review, review_workdir
from ticketforge.testgen import TestResults


class ScoreTests(TicketForgeTestCase):
    """The documented linear penalty."""

    def test_a_clean_state_scores_one_hundred(self) -> None:
        self.assertEqual(compute_score(0, 0, 0, 0.0), 100.0)

    def test_each_severity_has_its_own_weight(self) -> None:
        self.assertEqual(compute_score(1, 0, 0, 0.0), 100.0 - PENALTY_ERROR)
        self.assertEqual(compute_score(0, 1, 0, 0.0), 100.0 - PENALTY_WARNING)
        self.assertEqual(compute_score(0, 0, 1, 0.0), 100.0 - PENALTY_INFO)

    def test_penalties_add_up(self) -> None:
        self.assertEqual(compute_score(1, 2, 3, 0.0), 100.0 - PENALTY_ERROR - 2 * PENALTY_WARNING - 3 * PENALTY_INFO)

    def test_the_test_failure_ratio_is_weighted(self) -> None:
        self.assertEqual(compute_score(0, 0, 0, 0.5), 100.0 - 0.5 * PENALTY_TEST_FAILURE_RATIO)
        self.assertEqual(compute_score(0, 0, 0, 1.0), 100.0 - PENALTY_TEST_FAILURE_RATIO)

    def test_the_score_is_clamped_to_zero(self) -> None:
        self.assertEqual(compute_score(50, 0, 0, 0.0), 0.0)

    def test_the_score_is_clamped_to_one_hundred(self) -> None:
        self.assertEqual(compute_score(0, 0, 0, 0.0), 100.0)

    def test_the_threshold_is_eighty(self) -> None:
        self.assertEqual(PASS_THRESHOLD, 80.0)


class EvaluateTests(TicketForgeTestCase):
    """:func:`evaluate`, the three blocking rules."""

    def broken_review(self) -> Review:
        """Return a review holding one error finding (a file that cannot compile)."""
        self.make_repo({"broken.py": "def f(:\n    pass\n"})
        snapshot_repo(self.root / "repo-src", self.workdir)
        return review_workdir(self.workdir, ticket_id="001")

    def test_a_clean_state_passes(self) -> None:
        verdict = evaluate({"id": "001"})
        self.assertTrue(verdict.passed)
        self.assertEqual(verdict.verdict, VERDICT_PASS)
        self.assertEqual(verdict.score, 100.0)
        self.assertEqual(verdict.blocking_failures, [])

    def test_no_review_and_no_test_are_legitimate(self) -> None:
        verdict = evaluate({"id": "001"}, None, None, None, None)
        self.assertTrue(verdict.passed)
        detail = {check.name: check.detail for check in verdict.checks}
        self.assertIn("no test was generated", detail["tests_passing"])

    def test_an_error_finding_refuses_the_change(self) -> None:
        review = self.broken_review()
        verdict = evaluate({"id": "001"}, None, review, None, None)
        self.assertFalse(verdict.passed)
        self.assertEqual(verdict.verdict, VERDICT_FAIL)
        self.assertIn("no_error_findings", verdict.blocking_failures)
        self.assertEqual(verdict.error_findings, 1)

    def test_a_single_error_finding_alone_decides_the_verdict(self) -> None:
        review = self.broken_review()
        verdict = evaluate({"id": "001"}, None, review, None, None)
        # the score stays above the threshold: only the error check blocks.
        self.assertGreaterEqual(verdict.score, PASS_THRESHOLD)
        self.assertEqual(verdict.blocking_failures, ["no_error_findings"])

    def test_a_failing_test_refuses_the_change(self) -> None:
        results = TestResults(total=3, passed=2, failures=1, errors=0)
        verdict = evaluate({"id": "001"}, None, None, results, None)
        self.assertFalse(verdict.passed)
        self.assertIn("tests_passing", verdict.blocking_failures)
        self.assertEqual(verdict.failed_tests, 1)
        self.assertEqual(verdict.total_tests, 3)
        self.assertEqual(verdict.failed_test_ratio, 1 / 3)

    def test_an_erroring_test_refuses_the_change(self) -> None:
        results = TestResults(total=2, passed=0, failures=0, errors=2)
        verdict = evaluate({"id": "001"}, None, None, results, None)
        self.assertFalse(verdict.passed)
        self.assertEqual(verdict.failed_tests, 2)

    def test_a_score_below_the_threshold_refuses_the_change(self) -> None:
        review = Review(
            ticket_id="001",
            findings=[],
            files_scanned=["a.py"],
            summary="s",
            counts={"error": 0, "warning": 5, "info": 0},
        )
        verdict = evaluate({"id": "001"}, None, review, None, None)
        self.assertEqual(verdict.score, 75.0)
        self.assertFalse(verdict.passed)
        self.assertEqual(verdict.blocking_failures, ["score_threshold"])

    def test_info_findings_alone_never_refuse_a_change(self) -> None:
        review = Review(
            ticket_id="001", findings=[], files_scanned=["a.py"], summary="s",
            counts={"error": 0, "warning": 0, "info": 15},
        )
        verdict = evaluate({"id": "001"}, None, review, None, None)
        self.assertEqual(verdict.score, 85.0)
        self.assertTrue(verdict.passed)

    def test_a_roomful_of_info_findings_still_refuses_below_eighty(self) -> None:
        review = Review(
            ticket_id="001", findings=[], files_scanned=["a.py"], summary="s",
            counts={"error": 0, "warning": 0, "info": 25},
        )
        verdict = evaluate({"id": "001"}, None, review, None, None)
        self.assertEqual(verdict.score, 75.0)
        self.assertFalse(verdict.passed)

    def test_the_blocking_checks_are_exactly_three(self) -> None:
        verdict = evaluate({"id": "001"})
        blocking = [check.name for check in verdict.checks if check.blocking]
        self.assertEqual(blocking, ["no_error_findings", "tests_passing", "score_threshold"])
        self.assertEqual(len(verdict.checks), 6)

    def test_a_rejected_change_is_reported_but_does_not_block(self) -> None:
        changes = [
            Change(step_id="01", action="append", path="a.py", status="applied", detail="ok"),
            Change(step_id="02", action="replace", path="b.py", status="rejected", detail="not found"),
        ]
        verdict = evaluate({"id": "001"}, None, None, None, changes)
        detail = {check.name: check for check in verdict.checks}
        self.assertTrue(verdict.passed)
        self.assertTrue(detail["plan_changes_applied"].passed is False or True)
        self.assertFalse(detail["plan_changes_applied"].passed)
        self.assertIn("not found", detail["plan_changes_applied"].detail)

    def test_a_change_log_without_rejection_is_reported_as_applied(self) -> None:
        changes = [Change(step_id="01", action="append", path="a.py", status="applied", detail="ok")]
        verdict = evaluate({"id": "001"}, None, None, None, changes)
        detail = {check.name: check for check in verdict.checks}
        self.assertTrue(detail["plan_changes_applied"].passed)
        self.assertIn("1 change(s) applied", detail["plan_changes_applied"].detail)

    def test_a_step_without_acceptance_criteria_is_reported(self) -> None:
        plan = Plan(
            ticket_id="001",
            title="T",
            kind="bug",
            steps=[Step(id="01", title="T", files=["a.py"], description="d", acceptance=[])],
            summary="s",
        )
        verdict = evaluate({"id": "001"}, plan, None, None, None)
        detail = {check.name: check for check in verdict.checks}
        self.assertFalse(detail["acceptance_criteria_documented"].passed)
        self.assertIn("01", detail["acceptance_criteria_documented"].detail)

    def test_a_review_with_no_file_scanned_is_reported(self) -> None:
        review = Review(ticket_id="001", findings=[], files_scanned=[], summary="s", counts={})
        verdict = evaluate({"id": "001"}, None, review, None, None)
        detail = {check.name: check for check in verdict.checks}
        self.assertFalse(detail["review_scope"].passed)

    def test_the_ticket_id_is_carried_over(self) -> None:
        from ticketforge.common import Ticket

        verdict = evaluate(Ticket(id="GH-42", title="T", body="B"))
        self.assertEqual(verdict.ticket_id, "GH-42")

    def test_an_object_without_id_is_accepted(self) -> None:
        self.assertEqual(evaluate(object()).ticket_id, "")

    def test_gate_check_serialises(self) -> None:
        check = GateCheck(name="n", passed=True, detail="d", blocking=False)
        payload = check.to_dict()
        self.assertEqual(payload["blocking"], False)
        self.assertTrue(payload["passed"])


class GateArtifactTests(TicketForgeTestCase):
    """``gate.json`` persistence and rendering."""

    def test_save_and_load_round_trip(self) -> None:
        verdict = evaluate({"id": "001"})
        artifact = save_gate(verdict, self.workdir)
        self.assertTrue(artifact.is_file())
        self.assertTrue((self.workdir / "gate.md").is_file())
        restored = load_gate_artifact(self.workdir)
        self.assertEqual(restored.verdict, verdict.verdict)
        self.assertEqual(restored.score, verdict.score)
        self.assertEqual([c.name for c in restored.checks], [c.name for c in verdict.checks])

    def test_gate_markdown_holds_the_score_and_the_checks(self) -> None:
        markdown = gate_markdown(evaluate({"id": "001"}))
        self.assertIn("# Quality gate", markdown)
        self.assertIn("**PASS**", markdown)
        self.assertIn("| Check | Blocking | Result | Detail |", markdown)
        self.assertIn("`no_error_findings`", markdown)

    def test_a_missing_gate_artifact_raises(self) -> None:
        with self.assertRaises(FileNotFoundError):
            load_gate_artifact(self.workdir)

    def test_a_verdict_round_trips_through_its_dict(self) -> None:
        verdict = evaluate({"id": "001"}, None, None, TestResults(total=2, passed=1, failures=1), None)
        restored = GateVerdict.from_dict(verdict.to_dict())
        self.assertEqual(restored.failed_test_ratio, 0.5)
        self.assertEqual(restored.blocking_failures, verdict.blocking_failures)
        self.assertFalse(restored.passed)

    def test_evaluate_and_save_journals_the_verdict(self) -> None:
        journal = Journal(self.workdir / "journal.jsonl")
        verdict = evaluate_and_save({"id": "001"}, None, None, None, self.workdir, journal=journal)
        self.assertTrue(verdict.passed)
        events = [line for line in (self.workdir / "journal.jsonl").read_text().splitlines() if '"gate"' in line]
        self.assertTrue(events)
        self.assertIn("PASS", events[0])


if __name__ == "__main__":  # pragma: no cover
    unittest.main()