"""Tests for :mod:`ticketforge.intake`: parsing, validation and persistence."""

from __future__ import annotations

import unittest
from pathlib import Path

from tests import TicketForgeTestCase

from ticketforge.common import ArtifactError, Journal, Ticket
from ticketforge.intake import (
    ALLOWED_LABELS,
    ALLOWED_PRIORITIES,
    METADATA_KEYS,
    MIN_BODY_CHARS,
    IntakeError,
    intake_from_file,
    intake_ticket,
    load_ticket_artifact,
    parse_ticket_markdown,
    validate_ticket,
    write_ticket,
)

#: A ticket long enough to pass the :data:`MIN_BODY_CHARS` check.
LONG_BODY = "The login helper ignores task ids that arrive as text, which is the defect."
TICKET_001 = "001-bug-login.json"


class IntakeFromMappingTests(TicketForgeTestCase):
    """A already parsed mapping is the simplest ticket source."""

    def test_mapping_is_validated_and_normalised(self) -> None:
        ticket = intake_ticket(
            {
                "id": "001",
                "title": "Bug: complete() ignores string ids",
                "body": LONG_BODY,
                "labels": ["BUG"],
                "priority": "HIGH",
                "status": "new",
            }
        )
        self.assertEqual(ticket.id, "001")
        self.assertEqual(ticket.kind, "bug")
        self.assertEqual(ticket.priority, "high")
        self.assertEqual(ticket.labels, ["bug"])
        self.assertEqual(ticket.status, "new")

    def test_labels_may_arrive_as_comma_separated_text(self) -> None:
        ticket = intake_ticket(
            {"id": "1", "title": "T", "body": LONG_BODY, "labels": "bug, docs", "priority": "low"}
        )
        self.assertEqual(ticket.labels, ["bug", "docs"])

    def test_labels_are_de_duplicated(self) -> None:
        ticket = intake_ticket(
            {"id": "1", "title": "T", "body": LONG_BODY, "labels": ["bug", "bug", "docs"]}
        )
        self.assertEqual(ticket.labels, ["bug", "docs"])

    def test_priority_defaults_to_medium(self) -> None:
        ticket = intake_ticket({"id": "1", "title": "T", "body": LONG_BODY, "labels": ["chore"]})
        self.assertEqual(ticket.priority, "medium")

    def test_missing_id_is_derived_from_the_title(self) -> None:
        ticket = intake_ticket({"title": "Fix the login bug", "body": LONG_BODY, "labels": ["bug"]})
        self.assertTrue(ticket.id.startswith("T-"))
        self.assertIn("fix", ticket.id.lower())

    def test_derived_id_is_stable(self) -> None:
        payload = {"title": "Fix the login bug", "body": LONG_BODY, "labels": ["bug"]}
        self.assertEqual(intake_ticket(dict(payload)).id, intake_ticket(dict(payload)).id)

    def test_a_ticket_object_is_accepted_back(self) -> None:
        original = intake_ticket(
            {"id": "42", "title": "T", "body": LONG_BODY, "labels": ["docs"], "priority": "low"}
        )
        again = intake_ticket(original)
        self.assertEqual(again.id, "42")
        self.assertEqual(again.title, "T")
        self.assertEqual(again.kind, "docs")


class IntakeFromJsonTextTests(TicketForgeTestCase):
    """A JSON document as text."""

    def test_json_text_is_parsed(self) -> None:
        ticket = intake_ticket(
            '{"id": "9", "title": "T", "body": "%s", "labels": ["feature"], "priority": "critical"}' % LONG_BODY
        )
        self.assertEqual(ticket.id, "9")
        self.assertEqual(ticket.kind, "feature")
        self.assertEqual(ticket.priority, "critical")

    def test_invalid_json_text_raises(self) -> None:
        with self.assertRaises(IntakeError):
            intake_ticket('{"id": "1", "title": ')

    def test_json_array_raises(self) -> None:
        with self.assertRaises(IntakeError):
            intake_ticket("[1, 2, 3]")

    def test_empty_source_raises(self) -> None:
        with self.assertRaises(IntakeError):
            intake_ticket("   ")

    def test_unsupported_source_type_raises(self) -> None:
        with self.assertRaises(IntakeError):
            intake_ticket(42)  # type: ignore[arg-type]


class IntakeFromMarkdownTests(TicketForgeTestCase):
    """A Markdown document."""

    def test_heading_metadata_and_body_are_separated(self) -> None:
        fields = parse_ticket_markdown(
            "# Fix the login bug\n\n- id: 7\n- labels: bug\n- priority: high\n\n"
            "Calling the helper with a stale session raises an opaque exception.\n"
        )
        self.assertEqual(fields["title"], "Fix the login bug")
        self.assertEqual(fields["id"], "7")
        self.assertEqual(fields["labels"], "bug")
        self.assertEqual(fields["priority"], "high")
        self.assertIn("stale session", fields["body"])

    def test_markdown_ticket_is_validated(self) -> None:
        ticket = intake_ticket(
            "# Fix the login bug\n\n- labels: bug\n\nCalling the helper with a stale session fails.\n"
        )
        self.assertEqual(ticket.kind, "bug")
        self.assertIn("stale session", ticket.body)

    def test_label_alias_is_normalised(self) -> None:
        fields = parse_ticket_markdown("# T\n\nLabel: bug, docs\n")
        self.assertEqual(fields["labels"], "bug, docs")

    def test_metadata_keys_cover_labels_and_priority(self) -> None:
        self.assertIn("labels", METADATA_KEYS)
        self.assertIn("priority", METADATA_KEYS)
        self.assertIn("id", METADATA_KEYS)

    def test_json_code_fence_inside_markdown_is_used(self) -> None:
        text = 'Intro text\n\n```json\n{"id": "9", "title": "T", "body": "%s", "labels": ["chore"]}\n```\n' % LONG_BODY
        self.assertEqual(intake_ticket(text).id, "9")

    def test_invalid_json_fence_falls_back_to_markdown(self) -> None:
        text = (
            "# Broken ticket\n\n- labels: chore\n\n```json\n{not json at all}\n```\n\n"
            "The rest of the body goes here and has to be long enough.\n"
        )
        ticket = intake_ticket(text)
        self.assertEqual(ticket.title, "Broken ticket")
        self.assertEqual(ticket.kind, "chore")
        self.assertIn("not json at all", ticket.body)


class ValidationTests(TicketForgeTestCase):
    """Every validation problem is reported as an :class:`IntakeError`."""

    def test_valid_ticket_has_no_problem(self) -> None:
        ticket = intake_ticket(
            {"id": "1", "title": "T", "body": LONG_BODY, "labels": ["bug"], "priority": "high"}
        )
        self.assertEqual(validate_ticket(ticket), [])

    def test_empty_title_is_refused(self) -> None:
        with self.assertRaises(IntakeError) as caught:
            intake_ticket({"id": "1", "title": "   ", "body": LONG_BODY, "labels": ["bug"]})
        self.assertIn("title", str(caught.exception))

    def test_short_body_is_refused(self) -> None:
        with self.assertRaises(IntakeError) as caught:
            intake_ticket({"id": "1", "title": "T", "body": "too short", "labels": ["bug"]})
        self.assertIn("body", str(caught.exception))

    def test_body_length_boundary_is_exact(self) -> None:
        self.assertEqual(len(intake_ticket({"id": "1", "title": "T", "body": "x" * MIN_BODY_CHARS, "labels": ["bug"]}).body), MIN_BODY_CHARS)
        with self.assertRaises(IntakeError):
            intake_ticket({"id": "1", "title": "T", "body": "x" * (MIN_BODY_CHARS - 1), "labels": ["bug"]})

    def test_missing_label_is_refused(self) -> None:
        with self.assertRaises(IntakeError) as caught:
            intake_ticket({"id": "1", "title": "T", "body": LONG_BODY})
        self.assertIn("label", str(caught.exception))

    def test_unknown_label_is_refused(self) -> None:
        with self.assertRaises(IntakeError) as caught:
            intake_ticket({"id": "1", "title": "T", "body": LONG_BODY, "labels": ["urgent"]})
        self.assertIn("urgent", str(caught.exception))
        for label in ALLOWED_LABELS:
            self.assertIn(label, str(caught.exception))

    def test_unknown_priority_is_refused(self) -> None:
        with self.assertRaises(IntakeError) as caught:
            intake_ticket(
                {"id": "1", "title": "T", "body": LONG_BODY, "labels": ["bug"], "priority": "yesterday"}
            )
        self.assertIn("yesterday", str(caught.exception))
        self.assertEqual(len(ALLOWED_PRIORITIES), 4)

    def test_several_problems_are_all_reported(self) -> None:
        with self.assertRaises(IntakeError) as caught:
            intake_ticket({"id": "1", "title": "", "body": "short", "labels": [], "priority": "nope"})
        message = str(caught.exception)
        for fragment in ("title", "body", "label", "priority"):
            self.assertIn(fragment, message)


class FileAndArtifactTests(TicketForgeTestCase):
    """Reading a ticket file, and writing/loading the ``ticket.json`` artifact."""

    def test_example_ticket_file_is_read(self) -> None:
        from tests import ticket_file

        ticket = intake_from_file(ticket_file(TICKET_001))
        self.assertEqual(ticket.id, "001")
        self.assertEqual(ticket.kind, "bug")
        self.assertEqual(ticket.priority, "high")
        self.assertEqual(ticket.source, str(ticket_file(TICKET_001)))

    def test_missing_file_raises(self) -> None:
        with self.assertRaises(IntakeError):
            intake_from_file(self.path("nope.json"))

    def test_write_ticket_creates_the_artifact(self) -> None:
        ticket = intake_ticket(
            {"id": "5", "title": "T", "body": LONG_BODY, "labels": ["bug"]}
        )
        journal = Journal(self.workdir / "journal.jsonl")
        artifact = write_ticket(ticket, self.workdir, journal=journal)
        self.assertEqual(artifact, self.workdir / "ticket.json")
        self.assertTrue(artifact.is_file())
        events = [line.split('"event": "')[1].split('"')[0] for line in artifact.with_name("journal.jsonl").read_text().splitlines() if line]
        self.assertIn("intake", events)

    def test_loaded_artifact_matches_the_written_ticket(self) -> None:
        ticket = intake_ticket(
            {"id": "5", "title": "Title", "body": LONG_BODY, "labels": ["feature"], "priority": "critical"}
        )
        write_ticket(ticket, self.workdir)
        restored = load_ticket_artifact(self.workdir)
        self.assertEqual(restored.id, "5")
        self.assertEqual(restored.kind, "feature")
        self.assertEqual(restored.priority, "critical")

    def test_missing_artifact_raises(self) -> None:
        with self.assertRaises(ArtifactError):
            load_ticket_artifact(self.workdir)

    def test_ticket_without_id_gets_one_from_the_title(self) -> None:
        target = self.path("ticket.md")
        target.write_text("# Fix the login bug\n\n- labels: bug\n\nThe helper ignores ids given as text.\n", encoding="utf-8")
        ticket = intake_from_file(target)
        self.assertTrue(ticket.id)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()