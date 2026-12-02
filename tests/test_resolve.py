"""Tests for :mod:`ticketforge.resolve`: the fix / re-test / re-gate loop."""

from __future__ import annotations

import unittest
from pathlib import Path
from unittest.mock import patch

from tests import TicketForgeTestCase

from ticketforge.common import ArtifactError, Journal
from ticketforge.gate import evaluate
from ticketforge.implement import apply_plan, snapshot_repo
from ticketforge.intake import intake_from_file, intake_ticket
from ticketforge.investigate import investigation_from_ticket
from ticketforge.plan import build_plan
from ticketforge.resolve import (
    AUTO_FIXABLE_RULES,
    MAX_ATTEMPTS,
    ResolveOutcome,
    ResolveState,
    auto_fix,
    load_resolve_state,
    resolve_loop,
    resolve_stage,
    save_resolve,
)
from ticketforge.review import Finding, Review, review_workdir
from ticketforge.run import execute_pipeline

TICKETS = Path(__file__).resolve().parents[1] / "examples" / "tickets"
DEMO_APP = Path(__file__).resolve().parents[1] / "demo_app"


class ConstantsTests(TicketForgeTestCase):
    """The documented limits of the loop."""

    def test_max_attempts_is_three(self) -> None:
        self.assertEqual(MAX_ATTEMPTS, 3)

    def test_the_auto_fixable_rules_are_the_bounded_policy(self) -> None:
        self.assertEqual(
            AUTO_FIXABLE_RULES,
            ("trailing_whitespace", "missing_final_newline", "unused_import"),
        )

    def test_a_compile_error_is_not_auto_fixable(self) -> None:
        self.assertNotIn("compile_error", AUTO_FIXABLE_RULES)
        self.assertNotIn("long_line", AUTO_FIXABLE_RULES)
        self.assertNotIn("todo_marker", AUTO_FIXABLE_RULES)


class AutoFixTests(TicketForgeTestCase):
    """The bounded auto-remediation policy."""

    def sandbox(self, files: dict[str, str]) -> Path:
        self.make_repo(files)
        snapshot_repo(self.root / "repo-src", self.workdir)
        return self.workdir

    def review_of(self, rel: str) -> Review:
        return review_workdir(self.workdir, ticket_id="T")

    def test_trailing_whitespace_is_stripped(self) -> None:
        self.sandbox({"ws.py": "x = 1   \ny = 2\t\n"})
        actions = auto_fix(self.workdir, self.review_of("repo/ws.py"))
        self.assertEqual(actions, ["repo/ws.py: trailing_whitespace (2 finding(s))"])
        self.assertEqual((self.workdir / "repo" / "ws.py").read_text(), "x = 1\ny = 2\n")

    def test_a_missing_final_newline_is_added(self) -> None:
        self.sandbox({"tail.py": "x = 1"})
        actions = auto_fix(self.workdir, self.review_of("repo/tail.py"))
        self.assertEqual(actions, ["repo/tail.py: missing_final_newline (1 finding(s))"])
        self.assertTrue((self.workdir / "repo" / "tail.py").read_text().endswith("\n"))

    def test_an_unused_import_is_removed(self) -> None:
        self.sandbox({"imp.py": "import os\nprint(1)\n"})
        auto_fix(self.workdir, self.review_of("repo/imp.py"))
        self.assertEqual((self.workdir / "repo" / "imp.py").read_text(), "print(1)\n")

    def test_an_import_whose_removal_breaks_the_file_is_kept(self) -> None:
        # ``if True:`` needs its body: dropping the import line would not compile.
        self.sandbox({"nested.py": "if True:\n    import os\n"})
        actions = auto_fix(self.workdir, self.review_of("repo/nested.py"))
        self.assertEqual(actions, [])
        self.assertEqual((self.workdir / "repo" / "nested.py").read_text(), "if True:\n    import os\n")

    def test_a_manual_finding_is_never_touched(self) -> None:
        self.sandbox({"broken.py": "def f(:\n    pass\n"})
        review = review_workdir(self.workdir, ticket_id="T")
        self.assertEqual(auto_fix(self.workdir, review), [])
        self.assertIn("compile_error", [finding.rule for finding in review.findings])

    def test_a_finding_outside_the_workdir_is_ignored(self) -> None:
        self.sandbox({"ws.py": "x = 1   \n"})
        review = Review(
            ticket_id="T",
            findings=[Finding(rule="trailing_whitespace", severity="info", file="repo/absent.py", line=1, message="m")],
            files_scanned=[],
            summary="s",
            counts={},
        )
        self.assertEqual(auto_fix(self.workdir, review), [])
        self.assertEqual((self.workdir / "repo" / "ws.py").read_text(), "x = 1   \n")


class ResolveLoopTests(TicketForgeTestCase):
    """:func:`resolve_loop` on real working directories."""

    def pipeline_workdir(self) -> Path:
        """Run the full factory on the demo bug ticket; the gate passes."""
        report = execute_pipeline(TICKETS / "001-bug-login.json", self.workdir, DEMO_APP)
        self.assertEqual(report.exit_code, 0)
        return self.workdir

    def failing_workdir(self, extra: dict[str, str] | None = None) -> Path:
        """A repository with a permanent error finding: the gate always refuses."""
        files = {"broken.py": "def f(:\n    pass\n"}
        files.update(extra or {})
        self.make_repo(files)
        execute_pipeline(TICKETS / "003-docs-readme.json", self.workdir, self.root / "repo-src")
        return self.workdir

    def test_a_passing_workdir_passes_on_the_first_attempt(self) -> None:
        state = load_resolve_state(self.pipeline_workdir())
        outcome = resolve_loop(state, self.workdir, 1)
        self.assertIsInstance(outcome, ResolveOutcome)
        self.assertEqual(outcome.attempts_used, 1)
        self.assertTrue(outcome.passed)
        self.assertEqual(outcome.verdict.verdict, "PASS")
        self.assertEqual(outcome.exit_code, 0)
        self.assertEqual(outcome.attempts[0].detail, "the gate accepted the change")

    def test_a_refused_workdir_is_auto_remediated_once(self) -> None:
        # The remediable finding is added *after* the pipeline, because the
        # pipeline itself already ran the resolve loop on the broken repository.
        state = load_resolve_state(self.failing_workdir())
        (self.workdir / "repo" / "ws.py").write_text("x = 1   \ny = 2   \n", encoding="utf-8")
        outcome = resolve_loop(state, self.workdir, 1)
        self.assertEqual(outcome.attempts_used, 2)
        self.assertFalse(outcome.passed)
        self.assertEqual(outcome.exit_code, 3)
        self.assertEqual(outcome.attempts[0].blocking_failures, ["no_error_findings"])
        self.assertTrue(outcome.attempts[0].actions)
        self.assertEqual(outcome.attempts[1].detail, "the loop stopped early: compile_error")

    def test_a_refused_workdir_with_nothing_fixable_stops_immediately(self) -> None:
        state = load_resolve_state(self.failing_workdir())
        outcome = resolve_loop(state, self.workdir, 1)
        self.assertEqual(outcome.attempts_used, 1)
        self.assertFalse(outcome.passed)
        self.assertEqual(outcome.attempts[0].detail, "the loop stopped early: compile_error")
        self.assertIn("no auto-remediable finding", outcome.attempts[0].actions[0])

    def test_the_loop_never_exceeds_three_attempts(self) -> None:
        state = load_resolve_state(self.failing_workdir())
        with patch("ticketforge.resolve.auto_fix", return_value=["synthetic remediation"]):
            outcome = resolve_loop(state, self.workdir, 1)
        self.assertEqual(outcome.attempts_used, 3)
        self.assertEqual(len(outcome.attempts), 3)
        self.assertFalse(outcome.passed)
        self.assertEqual(outcome.attempts[2].attempt, 3)
        self.assertEqual(outcome.attempts[2].detail, "last attempt: the gate still refuses the change")

    def test_a_larger_max_attempts_is_clamped_to_three(self) -> None:
        state = load_resolve_state(self.failing_workdir())
        with patch("ticketforge.resolve.auto_fix", return_value=["synthetic remediation"]):
            outcome = resolve_loop(state, self.workdir, 1, max_attempts=99)
        self.assertEqual(outcome.attempts_used, MAX_ATTEMPTS)

    def test_a_zero_max_attempts_still_runs_one_cycle(self) -> None:
        state = load_resolve_state(self.failing_workdir())
        outcome = resolve_loop(state, self.workdir, 1, max_attempts=0)
        self.assertEqual(outcome.attempts_used, 1)

    def test_the_loop_records_the_ticket_and_plan_of_the_state(self) -> None:
        state = load_resolve_state(self.failing_workdir())
        outcome = resolve_loop(state, self.workdir, 1)
        self.assertEqual(state.attempt, outcome.attempts_used)
        self.assertEqual(len(state.history), outcome.attempts_used)
        self.assertEqual(outcome.verdict.ticket_id, state.ticket.id)

    def test_the_outcome_serialises(self) -> None:
        state = load_resolve_state(self.failing_workdir())
        outcome = resolve_loop(state, self.workdir, 1)
        payload = outcome.to_dict()
        self.assertEqual(payload["attempts_used"], outcome.attempts_used)
        self.assertEqual(payload["final_verdict"], "FAIL")
        self.assertEqual(len(payload["attempts"]), outcome.attempts_used)


class ResolveArtifactTests(TicketForgeTestCase):
    """``resolve.json`` and ``resolve.md``."""

    def build_state(self) -> ResolveState:
        ticket = intake_from_file(TICKETS / "001-bug-login.json")
        investigation = investigation_from_ticket(ticket, DEMO_APP)
        plan = build_plan(ticket, investigation, DEMO_APP)
        snapshot_repo(DEMO_APP, self.workdir)
        apply_plan(plan, self.workdir)
        return ResolveState(ticket=ticket, plan=plan, workdir=self.workdir)

    def test_resolve_stage_persists_the_outcome(self) -> None:
        journal = Journal(self.workdir / "journal.jsonl")
        state = self.build_state()
        outcome = resolve_stage(state.ticket, state.plan, self.workdir, journal=journal)
        self.assertTrue((self.workdir / "resolve.json").is_file())
        self.assertTrue((self.workdir / "resolve.md").is_file())
        self.assertTrue(outcome.passed)
        markdown = (self.workdir / "resolve.md").read_text(encoding="utf-8")
        self.assertIn("# Resolve loop", markdown)
        self.assertIn(f"of {MAX_ATTEMPTS}", markdown)
        self.assertIn("## Attempt 1", markdown)
        events = [line for line in (self.workdir / "journal.jsonl").read_text().splitlines() if '"resolve"' in line]
        self.assertTrue(events)

    def test_save_resolve_writes_both_artifacts(self) -> None:
        state = self.build_state()
        outcome = resolve_loop(state, self.workdir, 1)
        artifact = save_resolve(outcome, self.workdir)
        self.assertEqual(artifact, self.workdir / "resolve.json")
        self.assertTrue((self.workdir / "resolve.md").is_file())

    def test_a_missing_ticket_artifact_raises(self) -> None:
        with self.assertRaises(ArtifactError):
            load_resolve_state(self.workdir)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()