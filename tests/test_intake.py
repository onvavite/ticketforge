"""Tests for `ticketforge intake`.

Contract: `intake <ticket.md> --out <dir>` parses a ticket file into
`ticket.json` (exit 0). Invalid input (missing front-matter, missing
required fields) exits 2; a real failure exits 1.

Note (verified 2 Dec 2026): a MISSING ticket file is NOT caught by the
implementation — it crashes with a FileNotFoundError traceback and
exits 1, not 2. That behaviour is tested as-is and flagged to the
coordinator as a wart, not papered over.
"""

import json
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import helpers


class TestIntakeNominal(unittest.TestCase):
    def setUp(self):
        self.tmp = helpers.tmpdir(self)

    def test_valid_ticket_produces_ticket_json(self):
        ticket = helpers.make_ticket(self.tmp)
        out = os.path.join(self.tmp, "out")
        proc = helpers.run_cli(["intake", ticket, "--out", out])
        self.assertEqual(proc.returncode, 0, proc.stderr)
        data = helpers.assert_json_file(self, os.path.join(out, "ticket.json"))
        self.assertEqual(data["id"], "TF-TEST-001")
        self.assertIn("average", json.dumps(data).lower())

    def test_ticket_json_is_valid_json_object(self):
        ticket = helpers.make_ticket(self.tmp)
        out = os.path.join(self.tmp, "out")
        proc = helpers.run_cli(["intake", ticket, "--out", out])
        self.assertEqual(proc.returncode, 0, proc.stderr)
        data = helpers.read_json(os.path.join(out, "ticket.json"))
        self.assertIsInstance(data, dict)
        self.assertTrue(data, "ticket.json must not be an empty object")

    def test_ticket_fields_preserved(self):
        ticket = helpers.make_ticket(self.tmp, title="Fix login redirect loop")
        out = os.path.join(self.tmp, "out")
        proc = helpers.run_cli(["intake", ticket, "--out", out])
        self.assertEqual(proc.returncode, 0, proc.stderr)
        data = helpers.read_json(os.path.join(out, "ticket.json"))
        self.assertEqual(data["title"], "Fix login redirect loop")
        self.assertEqual(data["change_type"], "add-function")
        self.assertEqual(data["target_file"], "calc.py")
        self.assertIsInstance(data["acceptance_criteria"], list)
        self.assertTrue(data["acceptance_criteria"])

    def test_acceptance_criteria_preserved(self):
        ticket = helpers.make_ticket(
            self.tmp, criteria=["average([2, 4]) returns 3.0"])
        out = os.path.join(self.tmp, "out")
        proc = helpers.run_cli(["intake", ticket, "--out", out])
        self.assertEqual(proc.returncode, 0, proc.stderr)
        blob = json.dumps(helpers.read_json(os.path.join(out, "ticket.json")))
        self.assertIn("average([2, 4]) returns 3.0", blob)

    def test_out_dir_created_when_missing(self):
        ticket = helpers.make_ticket(self.tmp)
        out = os.path.join(self.tmp, "deep", "nested", "out")
        self.assertFalse(os.path.exists(out))
        proc = helpers.run_cli(["intake", ticket, "--out", out])
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertTrue(os.path.isfile(os.path.join(out, "ticket.json")))

    def test_intake_is_idempotent(self):
        ticket = helpers.make_ticket(self.tmp)
        out = os.path.join(self.tmp, "out")
        first = helpers.run_cli(["intake", ticket, "--out", out])
        second = helpers.run_cli(["intake", ticket, "--out", out])
        self.assertEqual(first.returncode, 0, first.stderr)
        self.assertEqual(second.returncode, 0, second.stderr)
        data = helpers.read_json(os.path.join(out, "ticket.json"))
        self.assertEqual(data["id"], "TF-TEST-001")


class TestIntakeErrors(unittest.TestCase):
    def setUp(self):
        self.tmp = helpers.tmpdir(self)

    def test_missing_ticket_file_exits_1_not_2(self):
        # Wart (verified): FileNotFoundError is uncaught in intake, so a
        # missing file exits 1 with a traceback instead of usage error 2.
        missing = os.path.join(self.tmp, "no-such-ticket.md")
        proc = helpers.run_cli(
            ["intake", missing, "--out", os.path.join(self.tmp, "out")])
        self.assertEqual(proc.returncode, helpers.FAILURE_EXIT,
                         proc.stdout + proc.stderr)
        self.assertIn("FileNotFoundError", proc.stderr)

    def test_empty_ticket_exits_2(self):
        empty = helpers.write(os.path.join(self.tmp, "empty.md"), "")
        proc = helpers.run_cli(
            ["intake", empty, "--out", os.path.join(self.tmp, "out")])
        self.assertEqual(proc.returncode, helpers.USAGE_EXIT,
                         proc.stdout + proc.stderr)

    def test_ticket_without_front_matter_exits_2(self):
        plain = helpers.write(
            os.path.join(self.tmp, "plain.md"),
            "# Add a health endpoint\n\nJust a title and a body, no front-matter.\n")
        proc = helpers.run_cli(
            ["intake", plain, "--out", os.path.join(self.tmp, "out")])
        self.assertEqual(proc.returncode, helpers.USAGE_EXIT,
                         proc.stdout + proc.stderr)

    def test_ticket_missing_acceptance_criteria_exits_2(self):
        bad = helpers.write(os.path.join(self.tmp, "bad.md"),
                            "---\nid: TF-BAD-001\ntitle: No criteria\n---\n\nBody.\n")
        proc = helpers.run_cli(
            ["intake", bad, "--out", os.path.join(self.tmp, "out")])
        self.assertEqual(proc.returncode, helpers.USAGE_EXIT,
                         proc.stdout + proc.stderr)

    def test_ticket_missing_id_exits_2(self):
        bad = helpers.write(
            os.path.join(self.tmp, "bad2.md"),
            "---\ntitle: No id\nacceptance_criteria:\n  - \"something works\"\n---\n\nBody.\n")
        proc = helpers.run_cli(
            ["intake", bad, "--out", os.path.join(self.tmp, "out")])
        self.assertEqual(proc.returncode, helpers.USAGE_EXIT,
                         proc.stdout + proc.stderr)

    def test_no_ticket_json_written_on_invalid_input(self):
        empty = helpers.write(os.path.join(self.tmp, "empty.md"), "")
        out = os.path.join(self.tmp, "out")
        proc = helpers.run_cli(["intake", empty, "--out", out])
        self.assertNotEqual(proc.returncode, 0)
        self.assertFalse(
            os.path.isfile(os.path.join(out, "ticket.json")),
            "invalid intake must not produce ticket.json")

    def test_missing_out_flag_exits_2(self):
        ticket = helpers.make_ticket(self.tmp)
        proc = helpers.run_cli(["intake", ticket])
        self.assertEqual(proc.returncode, helpers.USAGE_EXIT,
                         proc.stdout + proc.stderr)

    def test_missing_positional_arg_exits_2(self):
        proc = helpers.run_cli(["intake"])
        self.assertEqual(proc.returncode, helpers.USAGE_EXIT,
                         proc.stdout + proc.stderr)


if __name__ == "__main__":
    unittest.main()
