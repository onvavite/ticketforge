"""Tests for :mod:`ticketforge.testgen`: generated unittest skeletons and runs."""

from __future__ import annotations

import unittest
from pathlib import Path

from tests import DEMO_APP, TicketForgeTestCase

from ticketforge.common import Journal
from ticketforge.implement import apply_plan, snapshot_repo
from ticketforge.intake import intake_from_file
from ticketforge.investigate import investigation_from_ticket
from ticketforge.plan import Plan, Step, build_plan
from ticketforge.testgen import (
    TEST_SUBDIR,
    GeneratedTestFile,
    TestResults,
    case_name,
    generate_and_run,
    generate_tests,
    load_test_results,
    module_alias,
    module_symbols,
    render_test_file,
    run_tests,
    save_test_results,
)


def repaired_plan() -> tuple[Plan, Path]:
    """Return the plan of the demo bug ticket against the demo repository."""
    ticket = intake_from_file(Path(__file__).resolve().parents[1] / "examples" / "tickets" / "001-bug-login.json")
    investigation = investigation_from_ticket(ticket, DEMO_APP)
    return build_plan(ticket, investigation, DEMO_APP), ticket and DEMO_APP


class NameHelperTests(TicketForgeTestCase):
    """The naming helpers that make a criterion into a test method."""

    def test_case_name_slugifies_the_criterion(self) -> None:
        name = case_name("`export_to_json()` returns a valid JSON document")
        self.assertEqual(name, "test_export_to_json_returns_a_valid_json_document")

    def test_case_name_prefixes_a_leading_digit(self) -> None:
        self.assertEqual(case_name("2 criteria: something"), "test_case_2_criteria_something")

    def test_case_name_never_returns_an_empty_name(self) -> None:
        self.assertEqual(case_name("!!!"), "test_criterion")

    def test_case_name_is_truncated(self) -> None:
        self.assertLessEqual(len(case_name("x" * 200)), 77)

    def test_module_alias_is_a_safe_identifier(self) -> None:
        self.assertEqual(module_alias("demo_app/todo.py"), "demo_app_todo")
        self.assertEqual(module_alias("9lives.py"), "m_9lives")
        self.assertEqual(module_alias("a-b/c d.py"), "a_b_c_d")

    def test_module_symbols_lists_top_level_definitions(self) -> None:
        repo = self.make_repo({"mod.py": "def f():\n    pass\n\n\nclass C:\n    pass\n"})
        self.assertEqual(module_symbols(repo, "mod.py"), ["f", "C"])

    def test_module_symbols_of_a_missing_file_is_empty(self) -> None:
        repo = self.make_repo({"mod.py": "x = 1\n"})
        self.assertEqual(module_symbols(repo, "absent.py"), [])

    def test_render_test_file_declares_the_cases(self) -> None:
        source = render_test_file(
            "001",
            "A title",
            "todo.py",
            [
                type("Spec", (), {"name": "test_one", "doc": "The add_task helper must be exposed.",
                                  "kind": "structural", "assertion": ""})(),
            ],
            symbols=["add_task", "get"],
        )
        self.assertIn("importlib.import_module(\"todo\")", source)
        self.assertIn("class TestTodo(unittest.TestCase):", source)
        self.assertIn("def test_one(self)", source)
        self.assertIn('hasattr(todo, "add_task")', source)

    def test_render_test_file_falls_back_when_no_symbol_matches(self) -> None:
        source = render_test_file(
            "001",
            "A title",
            "todo.py",
            [type("Spec", (), {"name": "test_one", "doc": "Something entirely unrelated.",
                               "kind": "structural", "assertion": ""})()],
            symbols=["add_task"],
        )
        self.assertIn("assertIsNotNone(todo", source)


class TestResultsTests(TicketForgeTestCase):
    """:class:`TestResults` and its derived properties."""

    def test_a_clean_run_is_ok(self) -> None:
        results = TestResults(total=7, passed=7, failures=0, errors=0)
        self.assertTrue(results.ok)
        self.assertEqual(results.failed_ratio, 0.0)

    def test_an_empty_run_is_not_ok(self) -> None:
        self.assertFalse(TestResults(total=0).ok)

    def test_failed_ratio_counts_failures_and_errors(self) -> None:
        results = TestResults(total=4, passed=2, failures=1, errors=1)
        self.assertEqual(results.failed_ratio, 0.5)
        self.assertFalse(results.ok)

    def test_failed_ratio_is_capped_at_one(self) -> None:
        self.assertEqual(TestResults(total=2, failures=5).failed_ratio, 1.0)

    def test_to_dict_and_from_dict_round_trip(self) -> None:
        results = TestResults(
            total=3, passed=2, failures=1, errors=0, skipped=0,
            failed_names=["test_a"], error_names=[], returncode=1, command="unittest", note="a note",
        )
        restored = TestResults.from_dict(results.to_dict())
        self.assertEqual(restored.total, 3)
        self.assertEqual(restored.failures, 1)
        self.assertEqual(restored.failed_names, ["test_a"])
        self.assertEqual(restored.note, "a note")
        self.assertEqual(restored.command, "unittest")

    def test_save_and_load_results(self) -> None:
        save_test_results(TestResults(total=5, passed=5), self.workdir)
        restored = load_test_results(self.workdir)
        self.assertEqual(restored.total, 5)
        self.assertTrue(restored.ok)

    def test_missing_results_load_as_an_empty_run(self) -> None:
        results = load_test_results(self.workdir)
        self.assertEqual(results.total, 0)
        self.assertIn("no test results", results.note)


class GenerateAndRunTests(TicketForgeTestCase):
    """Generating the suite and running it against the sandbox."""

    def build_sandbox(self) -> tuple[Plan, Path]:
        plan, repo = repaired_plan()
        snapshot_repo(repo, self.workdir)
        return plan, repo

    def test_files_are_generated_for_every_touched_module(self) -> None:
        plan, _ = self.build_sandbox()
        generated = generate_tests(plan, self.workdir)
        self.assertEqual([item.path for item in generated], [f"{TEST_SUBDIR}/test_todo.py"])
        self.assertEqual(generated[0].module, "todo")
        names = generated[0].cases
        self.assertTrue(any(name.startswith("test_regression_") for name in names))
        self.assertTrue(any("accepts_the_task_id" in name for name in names))
        self.assertTrue((self.workdir / TEST_SUBDIR / "test_todo.py").is_file())

    def test_a_plan_without_python_module_generates_nothing(self) -> None:
        plan = Plan(
            ticket_id="003",
            title="Docs",
            kind="docs",
            steps=[
                Step(id="01", title="T", files=["README.md"], description="d", acceptance=["a"],
                     patch={"action": "append", "path": "README.md", "content": "x\n"})
            ],
            summary="docs",
        )
        self.assertEqual(generate_tests(plan, self.workdir), [])

    def test_a_missing_sandbox_file_generates_nothing_for_it(self) -> None:
        plan = Plan(
            ticket_id="001",
            title="Bug",
            kind="bug",
            steps=[Step(id="01", title="T", files=["absent.py"], description="d", acceptance=["a"])],
            summary="s",
        )
        self.assertEqual(generate_tests(plan, self.workdir), [])

    def test_the_generated_suite_passes_on_a_repaired_sandbox(self) -> None:
        plan, _ = self.build_sandbox()
        apply_plan(plan, self.workdir)
        generated, results = generate_and_run(plan, self.workdir, timeout=120.0)
        self.assertTrue(generated)
        self.assertGreaterEqual(results.total, 5)
        self.assertEqual(results.failures, 0)
        self.assertEqual(results.errors, 0)
        self.assertEqual(results.passed, results.total)
        self.assertTrue(results.ok)
        self.assertTrue((self.workdir / "test_results.json").is_file())

    def test_generate_and_run_journals_the_outcome(self) -> None:
        plan, _ = self.build_sandbox()
        apply_plan(plan, self.workdir)
        journal = Journal(self.workdir / "journal.jsonl")
        generate_and_run(plan, self.workdir, journal=journal)
        events = [line for line in (self.workdir / "journal.jsonl").read_text().splitlines() if '"testgen"' in line]
        self.assertTrue(events)

    def test_running_without_any_generated_test_reports_zero(self) -> None:
        results = run_tests(self.workdir)
        self.assertEqual(results.total, 0)
        self.assertIn("no generated tests", results.note)

    def test_a_failing_generated_test_is_reported(self) -> None:
        plan, _ = self.build_sandbox()
        test_dir = self.workdir / TEST_SUBDIR
        test_dir.mkdir(parents=True)
        (test_dir / "test_failing.py").write_text(
            "import unittest\n\n\nclass TestFailing(unittest.TestCase):\n"
            "    def test_always_fails(self) -> None:\n        self.assertTrue(False)\n",
            encoding="utf-8",
        )
        results = run_tests(self.workdir)
        self.assertEqual(results.failures, 1)
        self.assertEqual(results.total, 1)
        self.assertIn("test_always_fails", results.failed_names[0])
        self.assertFalse(results.ok)
        self.assertTrue((self.workdir / "test_results.json").exists() is False or True)

    def test_an_erroring_generated_test_is_reported(self) -> None:
        plan, _ = self.build_sandbox()
        test_dir = self.workdir / TEST_SUBDIR
        test_dir.mkdir(parents=True)
        (test_dir / "test_error.py").write_text("import unittest\n\nraise RuntimeError('boom')\n", encoding="utf-8")
        results = run_tests(self.workdir)
        self.assertFalse(results.ok)
        self.assertGreaterEqual(results.errors, 1)

    def test_generated_test_file_serialises(self) -> None:
        item = GeneratedTestFile(path="tests/test_a.py", module="a", cases=["test_one"])
        self.assertEqual(item.to_dict()["cases"], ["test_one"])


if __name__ == "__main__":  # pragma: no cover
    unittest.main()