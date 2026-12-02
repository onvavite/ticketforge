"""Tests for :mod:`ticketforge.implement`: snapshots and declarative patches."""

from __future__ import annotations

import unittest
from pathlib import Path

from tests import PROJECT_ROOT, TicketForgeTestCase

from ticketforge.common import Journal
from ticketforge.implement import (
    REPO_SUBDIR,
    STATUS_APPLIED,
    STATUS_REJECTED,
    STATUS_SKIPPED,
    Change,
    PatchError,
    PatchPathError,
    apply_patch,
    apply_plan,
    load_changes,
    resolve_target,
    snapshot_repo,
    write_changes,
)
from ticketforge.plan import Step, Plan
from ticketforge.intake import intake_ticket


class SnapshotTests(TicketForgeTestCase):
    """The repository sandbox."""

    def test_snapshot_copies_the_repository(self) -> None:
        repo = self.make_repo({"todo.py": "x = 1\n", "pkg/mod.py": "y = 2\n"})
        sandbox = snapshot_repo(repo, self.workdir)
        self.assertEqual(sandbox, self.workdir / REPO_SUBDIR)
        self.assertTrue((sandbox / "todo.py").is_file())
        self.assertTrue((sandbox / "pkg" / "mod.py").is_file())

    def test_snapshot_ignores_caches(self) -> None:
        repo = self.make_repo({"todo.py": "x = 1\n", "__pycache__/todo.pyc": "junk", "keep.txt": "kept\n"})
        sandbox = snapshot_repo(repo, self.workdir)
        self.assertTrue((sandbox / "keep.txt").is_file())
        self.assertFalse((sandbox / "__pycache__").exists())

    def test_snapshot_replaces_an_existing_sandbox(self) -> None:
        repo = self.make_repo({"todo.py": "x = 1\n"})
        snapshot_repo(repo, self.workdir)
        (self.workdir / REPO_SUBDIR / "stale.py").write_text("stale\n", encoding="utf-8")
        sandbox = snapshot_repo(repo, self.workdir)
        self.assertFalse((sandbox / "stale.py").exists())

    def test_snapshot_can_keep_an_existing_sandbox(self) -> None:
        repo = self.make_repo({"todo.py": "x = 1\n"})
        snapshot_repo(repo, self.workdir)
        (self.workdir / REPO_SUBDIR / "kept.py").write_text("kept\n", encoding="utf-8")
        sandbox = snapshot_repo(repo, self.workdir, replace=False)
        self.assertTrue((sandbox / "kept.py").is_file())

    def test_snapshot_of_a_missing_directory_raises(self) -> None:
        with self.assertRaises(PatchError):
            snapshot_repo(self.root / "absent", self.workdir)


class ResolveTargetTests(TicketForgeTestCase):
    """Patch paths are resolved inside the sandbox and nowhere else."""

    def setUp(self) -> None:
        super().setUp()
        self.make_repo({"todo.py": "x = 1\n"})
        snapshot_repo(self.root / "repo-src", self.workdir)

    def test_a_plain_relative_path_resolves(self) -> None:
        target = resolve_target(self.workdir, "todo.py")
        self.assertEqual(target, (self.workdir / REPO_SUBDIR / "todo.py").resolve())

    def test_a_nested_relative_path_resolves(self) -> None:
        target = resolve_target(self.workdir, "pkg/mod.py")
        self.assertEqual(target, (self.workdir / REPO_SUBDIR / "pkg" / "mod.py").resolve())

    def test_a_parent_escape_is_refused(self) -> None:
        with self.assertRaises(PatchPathError):
            resolve_target(self.workdir, "../outside.py")

    def test_an_absolute_path_is_refused(self) -> None:
        with self.assertRaises(PatchPathError):
            resolve_target(self.workdir, "/etc/passwd")

    def test_a_deep_escape_is_refused(self) -> None:
        with self.assertRaises(PatchPathError):
            resolve_target(self.workdir, "pkg/../../outside.py")

    def test_an_empty_path_is_refused(self) -> None:
        with self.assertRaises(PatchPathError):
            resolve_target(self.workdir, "   ")

    def test_a_path_escaping_the_working_directory_is_refused(self) -> None:
        outside = self.root / "outside.txt"
        outside.write_text("outside\n", encoding="utf-8")
        with self.assertRaises(PatchPathError):
            resolve_target(self.workdir, "../outside.txt")

    def test_a_symlink_leaving_the_sandbox_is_refused(self) -> None:
        outside = self.root / "linked.txt"
        outside.write_text("outside\n", encoding="utf-8")
        link = self.workdir / REPO_SUBDIR / "link.txt"
        link.symlink_to(outside)
        with self.assertRaises(PatchPathError):
            resolve_target(self.workdir, "link.txt")

    def test_a_path_pointing_at_the_factory_package_is_refused(self) -> None:
        # The sandbox below the package directory would let a plan rewrite the
        # factory that is running it.
        with self.assertRaises(PatchPathError):
            resolve_target(PROJECT_ROOT / "ticketforge", "common.py")

    def test_a_path_outside_the_sandbox_but_inside_the_workdir_is_refused(self) -> None:
        with self.assertRaises(PatchPathError):
            resolve_target(self.workdir, "../work/other.txt")


class PatchActionTests(TicketForgeTestCase):
    """The three declarative patch actions."""

    def setUp(self) -> None:
        super().setUp()
        self.make_repo({"todo.py": "hello\nworld\n"})
        snapshot_repo(self.root / "repo-src", self.workdir)

    def change(self, patch: dict) -> Change:
        return apply_patch(patch, self.workdir)

    def test_create_file_writes_a_new_file(self) -> None:
        change = self.change({"action": "create_file", "path": "new.py", "content": "x = 1\n"})
        self.assertEqual(change.status, STATUS_APPLIED)
        self.assertEqual(change.path, "new.py")
        self.assertEqual(change.lines_after, 1)
        self.assertTrue(change.digest)
        self.assertEqual((self.workdir / REPO_SUBDIR / "new.py").read_text(), "x = 1\n")

    def test_create_file_is_idempotent(self) -> None:
        patch = {"action": "create_file", "path": "new.py", "content": "x = 1\n"}
        self.assertEqual(self.change(patch).status, STATUS_APPLIED)
        again = self.change(patch)
        self.assertEqual(again.status, STATUS_SKIPPED)
        self.assertIn("already exists", again.detail)

    def test_create_file_never_overwrites_a_different_file(self) -> None:
        self.change({"action": "create_file", "path": "new.py", "content": "x = 1\n"})
        rejected = self.change({"action": "create_file", "path": "new.py", "content": "x = 2\n"})
        self.assertEqual(rejected.status, STATUS_REJECTED)
        self.assertEqual((self.workdir / REPO_SUBDIR / "new.py").read_text(), "x = 1\n")

    def test_append_adds_content(self) -> None:
        change = self.change({"action": "append", "path": "todo.py", "content": "appended\n"})
        self.assertEqual(change.status, STATUS_APPLIED)
        self.assertEqual((self.workdir / REPO_SUBDIR / "todo.py").read_text(), "hello\nworld\nappended\n")

    def test_append_adds_a_newline_when_the_file_lacks_one(self) -> None:
        (self.workdir / REPO_SUBDIR / "todo.py").write_text("hello\nworld", encoding="utf-8")
        self.change({"action": "append", "path": "todo.py", "content": "appended\n"})
        self.assertEqual((self.workdir / REPO_SUBDIR / "todo.py").read_text(), "hello\nworld\nappended\n")

    def test_append_is_idempotent(self) -> None:
        patch = {"action": "append", "path": "todo.py", "content": "appended\n"}
        self.assertEqual(self.change(patch).status, STATUS_APPLIED)
        self.assertEqual(self.change(patch).status, STATUS_SKIPPED)

    def test_replace_replaces_the_first_occurrence(self) -> None:
        (self.workdir / REPO_SUBDIR / "todo.py").write_text("a\nb\na\n", encoding="utf-8")
        change = self.change({"action": "replace", "path": "todo.py", "old": "a\n", "new": "c\n"})
        self.assertEqual(change.status, STATUS_APPLIED)
        self.assertIn("1 of 2", change.detail)
        self.assertEqual((self.workdir / REPO_SUBDIR / "todo.py").read_text(), "c\nb\na\n")

    def test_replace_of_a_missing_text_is_rejected(self) -> None:
        change = self.change({"action": "replace", "path": "todo.py", "old": "absent", "new": "x"})
        self.assertEqual(change.status, STATUS_REJECTED)
        self.assertEqual((self.workdir / REPO_SUBDIR / "todo.py").read_text(), "hello\nworld\n")

    def test_replace_of_identical_text_is_skipped(self) -> None:
        change = self.change({"action": "replace", "path": "todo.py", "old": "hello", "new": "hello"})
        self.assertEqual(change.status, STATUS_SKIPPED)

    def test_replace_on_a_missing_file_is_rejected(self) -> None:
        change = self.change({"action": "replace", "path": "absent.py", "old": "a", "new": "b"})
        self.assertEqual(change.status, STATUS_REJECTED)
        self.assertIn("does not exist", change.detail)


class MalformedPatchTests(TicketForgeTestCase):
    """A malformed patch raises instead of guessing."""

    def setUp(self) -> None:
        super().setUp()
        self.make_repo({"todo.py": "x = 1\n"})
        snapshot_repo(self.root / "repo-src", self.workdir)

    def test_an_unknown_action_is_refused(self) -> None:
        with self.assertRaises(PatchError):
            apply_patch({"action": "delete", "path": "todo.py"}, self.workdir)

    def test_a_create_file_without_content_is_refused(self) -> None:
        with self.assertRaises(PatchError):
            apply_patch({"action": "create_file", "path": "todo.py"}, self.workdir)

    def test_an_append_without_content_is_refused(self) -> None:
        with self.assertRaises(PatchError):
            apply_patch({"action": "append", "path": "todo.py", "content": ""}, self.workdir)

    def test_a_replace_without_old_is_refused(self) -> None:
        with self.assertRaises(PatchError):
            apply_patch({"action": "replace", "path": "todo.py", "new": "b"}, self.workdir)

    def test_a_non_object_patch_is_refused(self) -> None:
        with self.assertRaises(PatchError):
            apply_patch(["replace", "todo.py"], self.workdir)  # type: ignore[arg-type]

    def test_a_patch_escaping_the_workdir_is_refused(self) -> None:
        with self.assertRaises(PatchPathError):
            apply_patch({"action": "append", "path": "../outside.py", "content": "x\n"}, self.workdir)


class ApplyPlanTests(TicketForgeTestCase):
    """:func:`apply_plan` applies every step and journals nothing by itself."""

    def plan(self, *, with_patch: bool = True) -> Plan:
        ticket = intake_ticket(
            {"id": "P-1", "title": "T", "body": "A body long enough to be a valid ticket.", "labels": ["bug"]}
        )
        patch = {"action": "append", "path": "todo.py", "content": "appended\n"} if with_patch else None
        return Plan(
            ticket_id=ticket.id,
            title=ticket.title,
            kind="bug",
            steps=[Step(id="01", title="T", files=["todo.py"], description="d", acceptance=["a"], patch=patch)],
            summary="one step",
        )

    def test_a_step_without_a_patch_is_left_to_a_human(self) -> None:
        self.make_repo({"todo.py": "x = 1\n"})
        snapshot_repo(self.root / "repo-src", self.workdir)
        changes = apply_plan(self.plan(with_patch=False), self.workdir)
        self.assertEqual(len(changes), 1)
        self.assertEqual(changes[0].action, "manual")
        self.assertEqual(changes[0].status, STATUS_SKIPPED)
        self.assertIn("human", changes[0].detail)

    def test_applied_changes_carry_the_step_id(self) -> None:
        self.make_repo({"todo.py": "x = 1\n"})
        snapshot_repo(self.root / "repo-src", self.workdir)
        changes = apply_plan(self.plan(), self.workdir)
        self.assertEqual(changes[0].step_id, "01")
        self.assertEqual(changes[0].status, STATUS_APPLIED)
        self.assertTrue(changes[0].created_at.endswith("Z"))

    def test_a_missing_sandbox_raises(self) -> None:
        with self.assertRaises(PatchError):
            apply_plan(self.plan(), self.workdir / "empty")


class ChangeArtifactTests(TicketForgeTestCase):
    """``changes.json`` round trip."""

    def test_write_and_load_changes(self) -> None:
        self.make_repo({"todo.py": "x = 1\n"})
        snapshot_repo(self.root / "repo-src", self.workdir)
        plan = Plan(
            ticket_id="P-1",
            title="T",
            kind="bug",
            steps=[
                Step(
                    id="01",
                    title="T",
                    files=["todo.py"],
                    description="d",
                    acceptance=["a"],
                    patch={"action": "append", "path": "todo.py", "content": "appended\n"},
                )
            ],
            summary="s",
        )
        journal = Journal(self.workdir / "journal.jsonl")
        changes = apply_plan(plan, self.workdir)
        artifact = write_changes(changes, self.workdir)
        self.assertTrue(artifact.is_file())
        payload = artifact.read_text(encoding="utf-8")
        for field in ('"total"', '"applied"', '"skipped"', '"rejected"', '"changes"'):
            self.assertIn(field, payload)
        restored = load_changes(self.workdir)
        self.assertEqual(len(restored), len(changes))
        self.assertEqual(restored[0].status, STATUS_APPLIED)
        self.assertEqual(restored[0].path, "todo.py")

    def test_a_missing_changes_artifact_raises(self) -> None:
        with self.assertRaises(FileNotFoundError):
            load_changes(self.workdir)

    def test_change_round_trips_through_its_dict(self) -> None:
        change = Change(step_id="01", action="append", path="todo.py", status=STATUS_APPLIED, detail="d")
        restored = Change.from_dict(change.to_dict())
        self.assertEqual(restored.step_id, "01")
        self.assertEqual(restored.digest, "")


if __name__ == "__main__":  # pragma: no cover
    unittest.main()