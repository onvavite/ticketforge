"""Tests for :mod:`ticketforge.review`: the local, rule based code review."""

from __future__ import annotations

import unittest
from pathlib import Path

from tests import TicketForgeTestCase

from ticketforge.common import Journal
from ticketforge.intake import intake_from_file
from ticketforge.review import (
    MAX_LINE_LENGTH,
    SEVERITY_ERROR,
    SEVERITY_INFO,
    SEVERITY_WARNING,
    Finding,
    Review,
    collect_python_files,
    load_review_artifact,
    qodo_handoff,
    review_markdown,
    review_paths,
    review_source,
    review_workdir,
    save_review,
)

CLEAN_SOURCE = '"""A clean module."""\n\n\ndef compute(a: int, b: int) -> int:\n    """Return the sum."""\n    return a + b\n'


class RuleTests(TicketForgeTestCase):
    """Every rule of the reviewer, on a file written for it."""

    def review(self, source: str, name: str = "mod.py") -> list[Finding]:
        target = self.path("files") / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(source, encoding="utf-8")
        return review_source(target, name)

    def rules(self, source: str, name: str = "mod.py") -> list[str]:
        return [finding.rule for finding in self.review(source, name)]

    def test_a_clean_file_has_no_finding(self) -> None:
        self.assertEqual(self.review(CLEAN_SOURCE), [])

    def test_a_broken_file_reports_a_compile_error(self) -> None:
        findings = self.review("def f(:\n    pass\n", "broken.py")
        self.assertEqual([finding.rule for finding in findings], ["compile_error"])
        self.assertEqual(findings[0].severity, SEVERITY_ERROR)

    def test_a_long_line_reports_a_warning(self) -> None:
        findings = self.review("x = '" + "a" * (MAX_LINE_LENGTH + 10) + "'\n")
        self.assertEqual([finding.rule for finding in findings], ["long_line"])
        self.assertEqual(findings[0].severity, SEVERITY_WARNING)
        self.assertIn(str(MAX_LINE_LENGTH), findings[0].message)

    def test_a_todo_marker_reports_a_warning(self) -> None:
        findings = self.review(CLEAN_SOURCE + "# TODO: repair this later\n")
        self.assertIn("todo_marker", [finding.rule for finding in findings])

    def test_a_bare_except_reports_a_warning(self) -> None:
        findings = self.review("try:\n    pass\nexcept:\n    pass\n")
        rules = [finding.rule for finding in findings]
        self.assertIn("bare_except", rules)
        self.assertEqual([f for f in findings if f.rule == "bare_except"][0].severity, SEVERITY_WARNING)

    def test_an_unused_import_reports_a_warning(self) -> None:
        findings = self.review("import json\n\n\ndef f() -> int:\n    return 1\n")
        self.assertEqual([finding.rule for finding in findings], ["unused_import"])
        self.assertEqual(findings[0].severity, SEVERITY_WARNING)
        self.assertEqual(findings[0].line, 1)

    def test_a_used_import_is_not_reported(self) -> None:
        self.assertEqual(self.rules("import json\n\nprint(json.dumps({}))\n"), [])

    def test_future_annotations_is_never_reported(self) -> None:
        self.assertEqual(self.rules("from __future__ import annotations\n\nprint(1)\n"), [])

    def test_trailing_whitespace_reports_an_info(self) -> None:
        findings = self.review("x = 1   \n")
        self.assertEqual([finding.rule for finding in findings], ["trailing_whitespace"])
        self.assertEqual(findings[0].severity, SEVERITY_INFO)

    def test_a_missing_final_newline_reports_an_info(self) -> None:
        findings = self.review("x = 1")
        self.assertEqual([finding.rule for finding in findings], ["missing_final_newline"])
        self.assertEqual(findings[0].severity, SEVERITY_INFO)

    def test_a_tab_indent_reports_an_info(self) -> None:
        findings = self.review("if True:\n\tpass\n")
        self.assertIn("tab_indent", [finding.rule for finding in findings])

    def test_findings_are_sorted_by_severity(self) -> None:
        source = (
            "import json\n"
            + "x = '" + "a" * (MAX_LINE_LENGTH + 5) + "'\n"
            + "# TODO: later\n"
            + "def f(:\n"
        )
        findings = self.review(source)
        severities = [finding.severity for finding in findings]
        self.assertEqual(severities, sorted(severities, key=lambda s: {SEVERITY_ERROR: 0, SEVERITY_WARNING: 1, SEVERITY_INFO: 2}[s]))
        self.assertEqual(findings[0].rule, "compile_error")

    def test_finding_round_trips_through_its_dict(self) -> None:
        finding = Finding(rule="long_line", severity=SEVERITY_WARNING, file="a.py", line=3, message="m")
        restored = Finding.from_dict(finding.to_dict())
        self.assertEqual(restored.line, 3)
        self.assertEqual(restored.rule, "long_line")


class CollectionTests(TicketForgeTestCase):
    """Collecting and relativising the files to review."""

    def test_collect_python_files_skips_the_caches(self) -> None:
        self.make_repo({"a.py": "x = 1\n", "__pycache__/b.py": "y = 1\n", ".venv/c.py": "z = 1\n"})
        base = self.root / "repo-src"
        self.assertEqual([path.name for path in collect_python_files([base])], ["a.py"])

    def test_collect_python_files_ignores_a_missing_directory(self) -> None:
        self.assertEqual(collect_python_files([self.root / "absent"]), [])

    def test_review_paths_reports_paths_relative_to_the_root(self) -> None:
        self.make_repo({"pkg/a.py": "x = 1\n", "b.py": "y = 1\n"})
        root = self.root / "repo-src"
        findings, scanned = review_paths(collect_python_files([root]), root)
        self.assertEqual(scanned, ["b.py", "pkg/a.py"])
        self.assertEqual(findings, [])


class ReviewWorkdirTests(TicketForgeTestCase):
    """``review_workdir`` and its artifacts."""

    def build_workdir(self) -> Path:
        self.make_repo({"todo.py": "x = 1\n", "broken.py": "def f(:\n"})
        from ticketforge.implement import snapshot_repo

        snapshot_repo(self.root / "repo-src", self.workdir)
        return self.workdir

    def test_the_review_counts_findings_by_severity(self) -> None:
        review = review_workdir(self.build_workdir(), ticket_id="001")
        self.assertEqual(review.ticket_id, "001")
        # review_workdir reports the files relative to the working directory.
        self.assertEqual(review.files_scanned, ["repo/broken.py", "repo/todo.py"])
        self.assertEqual(review.errors, 1)
        self.assertEqual(review.counts[SEVERITY_ERROR], 1)
        self.assertIn("1 error", review.summary)

    def test_a_clean_workdir_reports_no_finding(self) -> None:
        self.make_repo({"todo.py": "x = 1\n"})
        from ticketforge.implement import snapshot_repo

        snapshot_repo(self.root / "repo-src", self.workdir)
        review = review_workdir(self.workdir)
        self.assertEqual(review.findings, [])
        self.assertEqual(review.warnings, 0)
        self.assertEqual(review.infos, 0)

    def test_the_review_serialises_and_reloads(self) -> None:
        review = review_workdir(self.build_workdir(), ticket_id="001")
        json_path, markdown_path = save_review(review, self.workdir)
        self.assertTrue(json_path.is_file())
        self.assertTrue(markdown_path.is_file())
        restored = load_review_artifact(self.workdir)
        self.assertEqual(restored.ticket_id, "001")
        self.assertEqual(len(restored.findings), len(review.findings))
        self.assertEqual(restored.counts, review.counts)

    def test_a_missing_review_artifact_raises(self) -> None:
        with self.assertRaises(FileNotFoundError):
            load_review_artifact(self.workdir)

    def test_review_markdown_holds_a_table(self) -> None:
        review = review_workdir(self.build_workdir(), ticket_id="001")
        markdown = review_markdown(review)
        self.assertIn("# Local code review", markdown)
        self.assertIn("| Severity | Rule | File | Line | Message |", markdown)
        self.assertIn("compile_error", markdown)

    def test_review_markdown_of_a_clean_review_says_so(self) -> None:
        self.make_repo({"todo.py": "x = 1\n"})
        from ticketforge.implement import snapshot_repo

        snapshot_repo(self.root / "repo-src", self.workdir)
        self.assertIn("No finding", review_markdown(review_workdir(self.workdir)))


class QodoHandoffTests(TicketForgeTestCase):
    """The handoff an external reviewer receives."""

    def test_the_handoff_is_self_contained(self) -> None:
        ticket = intake_from_file(Path(__file__).resolve().parents[1] / "examples" / "tickets" / "001-bug-login.json")
        self.make_repo({"broken.py": "def f(:\n"})
        from ticketforge.implement import snapshot_repo

        snapshot_repo(self.root / "repo-src", self.workdir)
        review = review_workdir(self.workdir, ticket_id=ticket.id)
        text = qodo_handoff(review, ticket)
        for expected in (
            "# Review handoff -- Qodo",
            "## Ticket",
            ticket.id,
            "## Local review result",
            "## Findings",
            "## Scope reviewed",
            "## Reviewer focus",
            "## Definition of done",
            "`repo/broken.py`",
        ):
            self.assertIn(expected, text)

    def test_a_clean_handoff_says_there_is_no_finding(self) -> None:
        ticket = intake_from_file(Path(__file__).resolve().parents[1] / "examples" / "tickets" / "001-bug-login.json")
        self.make_repo({"todo.py": "x = 1\n"})
        from ticketforge.implement import snapshot_repo

        snapshot_repo(self.root / "repo-src", self.workdir)
        review = review_workdir(self.workdir, ticket_id=ticket.id)
        self.assertIn("No finding from the local rule set.", qodo_handoff(review, ticket))

    def test_the_review_stage_writes_the_handoff(self) -> None:
        from ticketforge.review import review_stage

        ticket = intake_from_file(Path(__file__).resolve().parents[1] / "examples" / "tickets" / "001-bug-login.json")
        self.make_repo({"todo.py": "x = 1\n"})
        from ticketforge.implement import snapshot_repo

        snapshot_repo(self.root / "repo-src", self.workdir)
        journal = Journal(self.workdir / "journal.jsonl")
        review = review_stage(ticket, self.workdir, journal=journal)
        handoff = self.workdir / "qodo_handoff.md"
        self.assertTrue(handoff.is_file())
        self.assertIn("Qodo", handoff.read_text(encoding="utf-8"))
        self.assertTrue([line for line in (self.workdir / "journal.jsonl").read_text().splitlines() if '"review"' in line])
        self.assertEqual(review.ticket_id, ticket.id)


class ReviewDataclassTests(TicketForgeTestCase):
    """The :class:`Review` value object."""

    def test_counts_drive_the_severity_properties(self) -> None:
        review = Review(
            ticket_id="T",
            findings=[],
            files_scanned=[],
            summary="s",
            counts={"error": 1, "warning": 2, "info": 3},
        )
        self.assertEqual((review.errors, review.warnings, review.infos), (1, 2, 3))

    def test_round_trip_keeps_the_counts(self) -> None:
        review = Review(
            ticket_id="T",
            findings=[Finding(rule="r", severity=SEVERITY_ERROR, file="a.py", line=1, message="m")],
            files_scanned=["a.py"],
            summary="s",
            counts={"error": 1, "warning": 0, "info": 0},
        )
        restored = Review.from_dict(review.to_dict())
        self.assertEqual(restored.errors, 1)
        self.assertEqual(restored.findings[0].rule, "r")


if __name__ == "__main__":  # pragma: no cover
    unittest.main()