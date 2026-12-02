"""Tests for :mod:`ticketforge.plan`: plan building and declarative patches."""

from __future__ import annotations

import unittest
from pathlib import Path

from tests import DEMO_APP, TicketForgeTestCase, ticket_file

from ticketforge.common import Journal
from ticketforge.intake import intake_from_file, intake_ticket
from ticketforge.investigate import Investigation, investigation_from_ticket
from ticketforge.plan import (
    CHANGELOG_TEMPLATE,
    CLI_DOCS_TEMPLATE,
    EXPORT_MODULE_TEMPLATE,
    FEATURE_STUB_TEMPLATE,
    Plan,
    Step,
    build_plan,
    find_repair_sites,
    load_plan_artifact,
    plan_markdown,
    plan_ticket,
    save_plan,
)

LONG_BODY = "The helper ignores ids that arrive as text and the task is never updated."

#: A repository holding the id-comparison defect signature.  The wording of the
#: ticket below is deliberate: the investigation only ranks a file when one of
#: its symbols matches a ticket keyword, hence the ``get`` function name.
BUGGY_REPO = {
    "todo.py": (
        '"""A tiny task manager."""\n\n\n'
        "def add(title):\n    return {\"id\": 1, \"title\": title, \"done\": False}\n\n\n"
        "def get(task_id, task):\n    # FIXME: string ids are silently ignored here\n"
        '    if task["id"] == task_id:\n        return task\n    return None\n'
    ),
    "notes.txt": "not python\n",
}


class RepairSiteTests(TicketForgeTestCase):
    """:func:`find_repair_sites` locates the id-comparison defect."""

    def test_repair_sites_are_found_in_a_buggy_repo(self) -> None:
        repo = self.make_repo(BUGGY_REPO)
        sites = find_repair_sites(repo, ["todo.py"])
        self.assertEqual([site.function for site in sites], ["get"])
        site = sites[0]
        self.assertEqual(site.file, "todo.py")
        self.assertEqual(site.lineno, 8)
        self.assertIn('task["id"] == task_id', site.original)

    def test_no_site_without_the_defect_signature(self) -> None:
        repo = self.make_repo({"clean.py": "def f(a, b):\n    return a == b\n"})
        self.assertEqual(find_repair_sites(repo, ["clean.py"]), [])

    def test_non_python_files_are_ignored(self) -> None:
        repo = self.make_repo(BUGGY_REPO)
        self.assertEqual(find_repair_sites(repo, ["notes.txt"]), [])

    def test_demo_app_holds_two_repair_sites(self) -> None:
        sites = find_repair_sites(DEMO_APP, ["todo.py", "__main__.py"])
        self.assertEqual(sorted(site.function for site in sites), ["complete", "get"])


class BugPlanTests(TicketForgeTestCase):
    """A bug ticket plan coercing ids to text."""

    def build(self, repo: Path):
        ticket = intake_ticket(
            {
                "id": "001",
                "title": "Bug: get() ignores string task ids",
                "body": LONG_BODY + " Calling get(\"1\") never finds task 1 at all.",
                "labels": ["bug"],
                "priority": "high",
            }
        )
        investigation = investigation_from_ticket(ticket, repo)
        return ticket, investigation, build_plan(ticket, investigation, repo)

    def test_the_investigation_ranks_the_buggy_file(self) -> None:
        repo = self.make_repo(BUGGY_REPO)
        ticket, investigation, _ = self.build(repo)
        self.assertIn("todo.py", investigation.relevant_files)

    def test_each_site_becomes_one_replace_step(self) -> None:
        repo = self.make_repo(BUGGY_REPO)
        ticket, _, plan = self.build(repo)
        self.assertEqual(plan.kind, "bug")
        self.assertEqual([step.id for step in plan.steps], ["01"])
        step = plan.steps[0]
        self.assertEqual(step.files, ["todo.py"])
        self.assertEqual(step.patch["action"], "replace")
        self.assertEqual(step.patch["path"], "todo.py")

    def test_the_patch_coerces_both_sides_to_text(self) -> None:
        repo = self.make_repo(BUGGY_REPO)
        ticket, _, plan = self.build(repo)
        new = plan.steps[0].patch["new"]
        self.assertIn('str(task["id"]) == str(task_id)', new)
        self.assertNotIn('task["id"] == task_id', new)
        self.assertIn("ids may arrive as text or as numbers", new)

    def test_the_stale_marker_is_dropped_and_reported(self) -> None:
        repo = self.make_repo(BUGGY_REPO)
        ticket, _, plan = self.build(repo)
        new = plan.steps[0].patch["new"]
        self.assertNotIn("FIXME", new)
        self.assertTrue(
            any("marker" in criterion for criterion in plan.steps[0].acceptance)
        )

    def test_acceptance_criteria_are_documented(self) -> None:
        repo = self.make_repo(BUGGY_REPO)
        ticket, _, plan = self.build(repo)
        for step in plan.steps:
            self.assertTrue(step.acceptance)

    def test_demo_ticket_plan_touches_only_todo_py(self) -> None:
        ticket = intake_from_file(ticket_file("001-bug-login.json"))
        investigation = investigation_from_ticket(ticket, DEMO_APP)
        plan = build_plan(ticket, investigation, DEMO_APP)
        self.assertEqual(len(plan.steps), 2)
        self.assertEqual({step.patch["path"] for step in plan.steps}, {"todo.py"})
        self.assertEqual(plan.modules, ["todo"])
        self.assertIn("demo_app", plan.summary)

    def test_a_bug_without_signature_falls_back_to_a_manual_step(self) -> None:
        repo = self.make_repo({"util.py": "def compute(a, b):\n    return a + b\n"})
        ticket = intake_ticket(
            {"id": "M-1", "title": "Bug: compute returns the wrong sum", "body": LONG_BODY, "labels": ["bug"]}
        )
        investigation = investigation_from_ticket(ticket, repo)
        plan = build_plan(ticket, investigation, repo)
        self.assertEqual(len(plan.steps), 1)
        step = plan.steps[0]
        self.assertIsNone(step.patch)
        self.assertIn("manually", step.description)
        self.assertEqual(plan.modules, ["util"])

    def test_a_bug_without_any_file_still_produces_a_step(self) -> None:
        repo = self.make_repo({"readme.txt": "nothing here\n"})
        ticket = intake_ticket(
            {"id": "M-2", "title": "Bug: nothing matches anything", "body": LONG_BODY, "labels": ["bug"]}
        )
        plan = build_plan(ticket, investigation_from_ticket(ticket, repo), repo)
        self.assertEqual([step.files for step in plan.steps], [["todo.py"]])


class OtherKindPlanTests(TicketForgeTestCase):
    """Feature, docs and chore plans."""

    def test_feature_plan_creates_the_export_module(self) -> None:
        ticket = intake_from_file(ticket_file("002-feature-export.json"))
        plan = build_plan(ticket, investigation_from_ticket(ticket, DEMO_APP), DEMO_APP)
        self.assertEqual([step.id for step in plan.steps], ["01", "02"])
        self.assertEqual(plan.steps[0].patch["action"], "create_file")
        self.assertEqual(plan.steps[0].patch["path"], "export.py")
        self.assertEqual(
            plan.steps[0].patch["content"],
            EXPORT_MODULE_TEMPLATE.format(ticket_id=ticket.id),
        )
        self.assertIn("export_to_json", plan.steps[0].patch["content"])
        self.assertEqual(plan.steps[1].patch["action"], "append")
        self.assertEqual(plan.steps[1].patch["content"], CLI_DOCS_TEMPLATE)
        self.assertEqual(plan.steps[1].files, ["README.md"])

    def test_feature_plan_without_a_known_template_declares_an_api(self) -> None:
        ticket = intake_ticket(
            {
                "id": "F-1",
                "title": "Feature: teleport the archive",
                "body": "Add a teleport helper that moves the archive somewhere else entirely.",
                "labels": ["feature"],
            }
        )
        repo = self.make_repo(
            {"archive.py": "def teleport_helper():\n    return 1\n", "other.py": "def make():\n    return 1\n"}
        )
        plan = build_plan(ticket, investigation_from_ticket(ticket, repo), repo)
        self.assertEqual(len(plan.steps), 1)
        self.assertEqual(plan.steps[0].patch["action"], "append")
        self.assertEqual(plan.steps[0].patch["path"], "archive.py")
        self.assertIn("teleport", plan.steps[0].patch["content"].lower())
        self.assertIn("NotImplementedError", plan.steps[0].patch["content"])

    def test_docs_plan_documents_the_command_line(self) -> None:
        ticket = intake_from_file(ticket_file("003-docs-readme.json"))
        plan = build_plan(ticket, investigation_from_ticket(ticket, DEMO_APP), DEMO_APP)
        self.assertEqual(len(plan.steps), 1)
        self.assertEqual(plan.steps[0].patch["path"], "README.md")
        self.assertEqual(plan.steps[0].patch["content"], CLI_DOCS_TEMPLATE)
        self.assertEqual(plan.modules, [])

    def test_chore_plan_appends_a_dated_changelog_entry(self) -> None:
        ticket = intake_ticket(
            {
                "id": "C-1",
                "title": "Chore: bump the internal helpers",
                "body": "The internal helpers have to be tidied up before the next release.",
                "labels": ["chore"],
            }
        )
        repo = self.make_repo({"mod.py": "x = 1\n"})
        plan = build_plan(ticket, investigation_from_ticket(ticket, repo), repo)
        step = plan.steps[0]
        self.assertEqual(step.files, ["CHANGELOG.md"])
        content = step.patch["content"]
        self.assertTrue(content.startswith("## "))
        self.assertIn("C-1", content)
        self.assertIn(ticket.title, content)
        self.assertEqual(content.count("\n"), CHANGELOG_TEMPLATE.count("\n"))
        self.assertEqual(
            content,
            CHANGELOG_TEMPLATE.format(
                date=content.splitlines()[0].removeprefix("## ").split(" ")[0],
                ticket_id="C-1",
                title=ticket.title,
                summary=ticket.body[:120],
            ),
        )

    def test_an_unknown_kind_falls_back_to_the_chore_builder(self) -> None:
        ticket = intake_ticket(
            {"id": "X-1", "title": "Mystery ticket", "body": LONG_BODY, "labels": ["chore"]}
        )
        repo = self.make_repo({"mod.py": "x = 1\n"})
        plan = build_plan(ticket, investigation_from_ticket(ticket, repo), repo)
        self.assertEqual(plan.kind, "chore")


class PlanSerialisationTests(TicketForgeTestCase):
    """:class:`Plan` and :class:`Step` JSON round trips."""

    def build_plan(self) -> Plan:
        ticket = intake_from_file(ticket_file("001-bug-login.json"))
        investigation = investigation_from_ticket(ticket, DEMO_APP)
        return build_plan(ticket, investigation, DEMO_APP)

    def test_to_dict_and_from_dict_round_trip(self) -> None:
        plan = self.build_plan()
        payload = plan.to_dict()
        self.assertEqual(payload["step_count"], len(plan.steps))
        self.assertEqual(payload["ticket_id"], "001")
        restored = Plan.from_dict(payload)
        self.assertEqual(restored.ticket_id, plan.ticket_id)
        self.assertEqual(restored.kind, plan.kind)
        self.assertEqual([s.id for s in restored.steps], [s.id for s in plan.steps])
        self.assertEqual(restored.steps[0].patch, plan.steps[0].patch)

    def test_from_dict_rejects_a_non_object(self) -> None:
        with self.assertRaises(ValueError):
            Plan.from_dict(["not", "a", "plan"])

    def test_step_from_dict_rejects_a_non_object(self) -> None:
        with self.assertRaises(ValueError):
            Step.from_dict("nope")

    def test_step_python_files_and_plan_modules(self) -> None:
        step = Step(id="1", title="T", files=["a.py", "README.md", "pkg/b.py"], description="d", acceptance=["a"])
        self.assertEqual(step.python_files, ["a.py", "pkg/b.py"])
        self.assertEqual(step.to_dict()["patch"], None)

    def test_plan_markdown_renders_every_step(self) -> None:
        plan = self.build_plan()
        markdown = plan_markdown(plan)
        self.assertIn("# Implementation plan", markdown)
        self.assertIn("## Step 01", markdown)
        self.assertIn("Acceptance criteria", markdown)
        self.assertIn("Declarative patch", markdown)
        self.assertIn("- [ ] ", markdown)

    def test_save_and_load_round_trip(self) -> None:
        plan = self.build_plan()
        json_path, markdown_path = save_plan(plan, self.workdir)
        self.assertTrue(json_path.is_file())
        self.assertTrue(markdown_path.is_file())
        restored = load_plan_artifact(self.workdir)
        self.assertEqual(restored.ticket_id, plan.ticket_id)
        self.assertEqual(len(restored.steps), len(plan.steps))

    def test_missing_artifact_raises(self) -> None:
        with self.assertRaises(FileNotFoundError):
            load_plan_artifact(self.workdir)

    def test_plan_ticket_persists_and_journals(self) -> None:
        ticket = intake_from_file(ticket_file("001-bug-login.json"))
        investigation = investigation_from_ticket(ticket, DEMO_APP)
        journal = Journal(self.workdir / "journal.jsonl")
        plan = plan_ticket(ticket, investigation, DEMO_APP, self.workdir, journal=journal)
        self.assertTrue((self.workdir / "plan.json").is_file())
        events = [line for line in (self.workdir / "journal.jsonl").read_text().splitlines() if '"plan"' in line]
        self.assertTrue(events)
        self.assertEqual(plan.repo, str(DEMO_APP))

    def test_investigation_root_is_the_default_repository(self) -> None:
        ticket = intake_from_file(ticket_file("001-bug-login.json"))
        investigation = investigation_from_ticket(ticket, DEMO_APP)
        plan = build_plan(ticket, investigation)  # no explicit repo
        self.assertEqual(plan.repo, str(DEMO_APP))

    def test_an_empty_investigation_root_defaults_to_the_current_directory(self) -> None:
        ticket = intake_from_file(ticket_file("001-bug-login.json"))
        investigation = Investigation(
            ticket_id="001", keywords=[], relevant_files=[], symbols=[], snippets=[], summary="", root=""
        )
        plan = build_plan(ticket, investigation)
        self.assertEqual(plan.repo, ".")


if __name__ == "__main__":  # pragma: no cover
    unittest.main()