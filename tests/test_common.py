"""Tests for :mod:`ticketforge.common`: exit codes, value objects and helpers."""

from __future__ import annotations

import json
import unittest
from pathlib import Path

from tests import TicketForgeTestCase

from ticketforge.common import (
    EXIT_CODE_LABELS,
    EXIT_ERROR,
    EXIT_GATE_REFUSED,
    EXIT_OK,
    EXIT_USAGE,
    STAGE_ERROR,
    STAGE_OK,
    STAGE_REFUSED,
    STAGE_SKIPPED,
    ArtifactError,
    Journal,
    StageResult,
    Ticket,
    ensure_dir,
    load_ticket,
    read_json,
    run_command,
    save_ticket,
    utc_now,
    write_json,
    write_jsonl,
)


class ExitCodeTests(TicketForgeTestCase):
    """The four exit codes are distinct, complete and labelled."""

    def test_exit_codes_are_distinct(self) -> None:
        codes = [EXIT_OK, EXIT_ERROR, EXIT_USAGE, EXIT_GATE_REFUSED]
        self.assertEqual(len(set(codes)), len(codes))
        self.assertEqual(codes, [0, 1, 2, 3])

    def test_every_code_has_a_label(self) -> None:
        for code in (EXIT_OK, EXIT_ERROR, EXIT_USAGE, EXIT_GATE_REFUSED):
            self.assertIn(code, EXIT_CODE_LABELS)
        self.assertEqual(EXIT_CODE_LABELS[EXIT_GATE_REFUSED], "gate_refused")

    def test_stage_statuses_are_distinct(self) -> None:
        statuses = [STAGE_OK, STAGE_SKIPPED, STAGE_ERROR, STAGE_REFUSED]
        self.assertEqual(len(set(statuses)), 4)


class TicketTests(TicketForgeTestCase):
    """The :class:`Ticket` value object."""

    def test_to_dict_is_json_serialisable(self) -> None:
        ticket = Ticket(
            id="42",
            title="Fix the thing",
            body="The thing is broken and it must be repaired.",
            labels=["bug"],
            priority="high",
            status="new",
            source="inline",
            created_at="2026-12-02T00:00:00Z",
        )
        payload = ticket.to_dict()
        self.assertEqual(payload["id"], "42")
        self.assertEqual(payload["labels"], ["bug"])
        self.assertEqual(payload["priority"], "high")
        self.assertEqual(payload["status"], "new")
        json.dumps(payload)  # must not raise

    def test_from_dict_round_trip(self) -> None:
        ticket = Ticket(id="7", title="T", body="B", labels=["docs"], priority="low")
        restored = Ticket.from_dict(ticket.to_dict())
        self.assertEqual(restored.id, ticket.id)
        self.assertEqual(restored.title, ticket.title)
        self.assertEqual(restored.labels, ["docs"])
        self.assertEqual(restored.kind, "docs")

    def test_from_dict_accepts_labels_as_text(self) -> None:
        ticket = Ticket.from_dict({"id": "1", "title": "T", "body": "B", "labels": "bug, docs"})
        self.assertEqual(ticket.labels, ["bug", "docs"])

    def test_from_dict_rejects_a_non_mapping(self) -> None:
        with self.assertRaises(ArtifactError):
            Ticket.from_dict(["not", "a", "mapping"])

    def test_kind_falls_back_to_chore(self) -> None:
        ticket = Ticket(id="1", title="T", body="B", labels=[])
        self.assertEqual(ticket.kind, "chore")

    def test_kind_ignores_unknown_labels(self) -> None:
        ticket = Ticket(id="1", title="T", body="B", labels=["urgent", "feature"])
        self.assertEqual(ticket.kind, "feature")

    def test_slug_is_filesystem_safe(self) -> None:
        ticket = Ticket(id="1", title="Fix the login bug!", body="B")
        slug = ticket.slug()
        self.assertNotIn("!", slug)
        self.assertNotIn(" ", slug)
        self.assertEqual(slug, slug.lower())
        self.assertLessEqual(len(slug), 48)

    def test_empty_title_slug_falls_back(self) -> None:
        ticket = Ticket(id="1", title="!!!", body="B")
        self.assertEqual(ticket.slug(), "untitled")

    def test_save_and_load_ticket_artifact(self) -> None:
        target = self.path("artifacts") / "ticket.json"
        ticket = Ticket(id="9", title="Title", body="Body", labels=["chore"])
        save_ticket(target, ticket)
        self.assertTrue(target.exists())
        restored = load_ticket(target)
        self.assertEqual(restored.id, "9")
        self.assertEqual(restored.kind, "chore")

    def test_load_ticket_from_unreadable_file_raises(self) -> None:
        target = self.path("broken") / "ticket.json"
        target.parent.mkdir(parents=True)
        target.write_text("{ not json", encoding="utf-8")
        with self.assertRaises(ArtifactError):
            load_ticket(target)


class StageResultTests(TicketForgeTestCase):
    """:class:`StageResult` serialisation."""

    def test_to_dict_rounds_the_duration(self) -> None:
        result = StageResult(name="intake", status=STAGE_OK, duration_s=1.234567)
        payload = result.to_dict()
        self.assertEqual(payload["name"], "intake")
        self.assertEqual(payload["status"], "ok")
        self.assertEqual(payload["duration_s"], 1.2346)
        self.assertEqual(payload["artifacts"], [])


class JsonHelperTests(TicketForgeTestCase):
    """The typed JSON/JSONL helpers."""

    def test_write_then_read_json_round_trip(self) -> None:
        target = self.path("nested") / "deep" / "payload.json"
        written = write_json(target, {"a": [1, 2, 3], "b": {"c": True}})
        self.assertTrue(written.exists())
        self.assertEqual(read_json(target)["b"]["c"], True)

    def test_write_json_creates_missing_parents(self) -> None:
        target = self.path("a") / "b" / "c.json"
        write_json(target, {"x": 1})
        self.assertTrue(target.is_file())

    def test_read_json_on_a_missing_file_raises(self) -> None:
        with self.assertRaises(ArtifactError):
            read_json(self.path("does-not-exist.json"))

    def test_read_json_on_invalid_json_raises(self) -> None:
        target = self.path("invalid.json")
        target.write_text("{oops", encoding="utf-8")
        with self.assertRaises(ArtifactError):
            read_json(target)

    def test_write_json_stringifies_unknown_objects(self) -> None:
        # ``write_json`` uses ``default=str``: anything JSON does not know is
        # written as its text representation instead of failing the stage.
        target = self.path("coerced.json")

        class NotSerialisable:
            def __str__(self) -> str:
                return "coerced-value"

        write_json(target, {"object": NotSerialisable()})
        self.assertEqual(read_json(target)["object"], "coerced-value")

    def test_write_jsonl_appends_records(self) -> None:
        target = self.path("log.jsonl")
        write_jsonl(target, [{"n": 1}])
        write_jsonl(target, [{"n": 2}, {"n": 3}])
        rows = [json.loads(line) for line in target.read_text(encoding="utf-8").splitlines() if line]
        self.assertEqual([row["n"] for row in rows], [1, 2, 3])

    def test_ensure_dir_is_idempotent(self) -> None:
        target = self.path("dir") / "inner"
        self.assertEqual(ensure_dir(target), target)
        ensure_dir(target)
        self.assertTrue(target.is_dir())


class JournalTests(TicketForgeTestCase):
    """The append-only JSON Lines journal."""

    def test_journal_records_timestamped_events(self) -> None:
        journal = Journal(self.path("journal.jsonl"))
        journal.log("intake", ticket_id="001")
        journal.log("gate", verdict="PASS")
        rows = [json.loads(line) for line in self.path("journal.jsonl").read_text().splitlines() if line]
        self.assertEqual([row["event"] for row in rows], ["intake", "gate"])
        self.assertEqual(rows[0]["ticket_id"], "001")
        self.assertTrue(rows[0]["ts"].endswith("Z"))

    def test_journal_creates_its_parent_directory(self) -> None:
        journal = Journal(self.path("missing") / "journal.jsonl")
        journal.log("only-one")
        self.assertTrue((self.path("missing") / "journal.jsonl").is_file())


class TimeAndCommandTests(TicketForgeTestCase):
    """:func:`utc_now` and :func:`run_command`."""

    def test_utc_now_is_iso_utc(self) -> None:
        stamp = utc_now()
        self.assertTrue(stamp.endswith("Z"))
        self.assertIn("T", stamp)

    def test_run_command_captures_stdout(self) -> None:
        result = run_command(["python3", "-c", "print('hello')"], timeout=30.0)
        self.assertEqual(result.returncode, 0)
        self.assertEqual(result.stdout.strip(), "hello")

    def test_run_command_reports_a_missing_binary(self) -> None:
        result = run_command(["/definitely/not/a/binary", "x"])
        self.assertEqual(result.returncode, 127)
        self.assertFalse(result.timed_out)

    def test_run_command_reports_a_timeout(self) -> None:
        result = run_command(["sleep", "5"], timeout=0.2)
        self.assertEqual(result.returncode, 124)
        self.assertTrue(result.timed_out)

    def test_command_result_to_dict_truncates_output(self) -> None:
        result = run_command(["python3", "-c", "print('x')"], timeout=30.0)
        payload = result.to_dict()
        self.assertEqual(payload["argv"], ["python3", "-c", "print('x')"])
        self.assertEqual(payload["returncode"], 0)
        self.assertEqual(payload["stdout"], ["x"])

    def test_run_command_merges_the_environment(self) -> None:
        result = run_command(
            ["python3", "-c", "import os; print(os.environ['TICKETFORGE_PROBE'])"],
            env={"TICKETFORGE_PROBE": "probe-value"},
            timeout=30.0,
        )
        self.assertEqual(result.stdout.strip(), "probe-value")

    def test_run_command_honours_the_working_directory(self) -> None:
        result = run_command(["python3", "-c", "import os; print(os.getcwd())"], cwd=self.root, timeout=30.0)
        self.assertEqual(Path(result.stdout.strip()), Path(self.root).resolve())


if __name__ == "__main__":  # pragma: no cover
    unittest.main()