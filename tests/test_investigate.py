"""Tests for `ticketforge investigate`.

Contract: `investigate --ticket <ticket.json> --repo <path>
--out <investigation.md>` writes the investigation (and
`investigation.json` next to it) describing the relevant code.
``--out`` is a FILE path, not a directory.
"""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import helpers


def _intake_ticket(tmp):
    """Run intake once; return (ticket.json path, out dir)."""
    ticket = helpers.make_ticket(tmp)
    out = os.path.join(tmp, "intake-out")
    proc = helpers.run_cli(["intake", ticket, "--out", out])
    assert proc.returncode == 0, proc.stderr
    return os.path.join(out, "ticket.json"), out


class TestInvestigateNominal(unittest.TestCase):
    def setUp(self):
        self.tmp = helpers.tmpdir(self)
        self.ticket_json, _ = _intake_ticket(self.tmp)
        self.target = helpers.make_target(os.path.join(self.tmp, "target"))

    def _investigate(self, out_name="investigation.md"):
        out = os.path.join(self.tmp, "inv-out", out_name)
        proc = helpers.run_cli([
            "investigate", "--ticket", self.ticket_json,
            "--repo", self.target, "--out", out])
        return proc, out

    def test_investigation_md_created(self):
        proc, path = self._investigate()
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertTrue(os.path.isfile(path), "investigation.md missing")

    def test_investigation_json_created_alongside(self):
        proc, path = self._investigate()
        self.assertEqual(proc.returncode, 0, proc.stderr)
        sibling = os.path.join(os.path.dirname(path), "investigation.json")
        data = helpers.assert_json_file(self, sibling)
        self.assertIn("files", data)
        self.assertTrue(
            any(f["file"] == "calc.py" for f in data["files"]),
            "investigation.json does not rank calc.py: {}".format(data["files"]))

    def test_investigation_mentions_target_files(self):
        proc, path = self._investigate()
        self.assertEqual(proc.returncode, 0, proc.stderr)
        with open(path) as fh:
            text = fh.read()
        # A real investigation names the code it looked at.
        self.assertIn("calc.py", text)

    def test_investigation_mentions_ticket_subject(self):
        proc, path = self._investigate()
        self.assertEqual(proc.returncode, 0, proc.stderr)
        with open(path) as fh:
            text = fh.read().lower()
        self.assertIn("average", text)

    def test_investigation_is_not_empty_boilerplate(self):
        proc, path = self._investigate()
        self.assertEqual(proc.returncode, 0, proc.stderr)
        with open(path) as fh:
            text = fh.read()
        self.assertGreater(len(text.strip()), 50,
                           "investigation.md suspiciously short")

    def test_investigation_ranks_by_keyword_overlap(self):
        proc, path = self._investigate()
        self.assertEqual(proc.returncode, 0, proc.stderr)
        data = helpers.read_json(
            os.path.join(os.path.dirname(path), "investigation.json"))
        scores = [f["score"] for f in data["files"]]
        self.assertEqual(scores, sorted(scores, reverse=True),
                         "files are not ranked by descending score")


class TestInvestigateErrors(unittest.TestCase):
    def setUp(self):
        self.tmp = helpers.tmpdir(self)
        self.ticket_json, _ = _intake_ticket(self.tmp)
        self.target = helpers.make_target(os.path.join(self.tmp, "target"))

    def test_missing_ticket_json_exits_2(self):
        proc = helpers.run_cli([
            "investigate", "--ticket", os.path.join(self.tmp, "nope.json"),
            "--repo", self.target,
            "--out", os.path.join(self.tmp, "o", "investigation.md")])
        self.assertEqual(proc.returncode, helpers.USAGE_EXIT,
                         proc.stdout + proc.stderr)

    def test_malformed_ticket_json_exits_2(self):
        bad = helpers.write(os.path.join(self.tmp, "bad.json"), "{not json")
        proc = helpers.run_cli([
            "investigate", "--ticket", bad,
            "--repo", self.target,
            "--out", os.path.join(self.tmp, "o", "investigation.md")])
        self.assertEqual(proc.returncode, helpers.USAGE_EXIT,
                         proc.stdout + proc.stderr)

    def test_missing_repo_path_exits_2(self):
        proc = helpers.run_cli([
            "investigate", "--ticket", self.ticket_json,
            "--repo", os.path.join(self.tmp, "no-such-repo"),
            "--out", os.path.join(self.tmp, "o", "investigation.md")])
        self.assertEqual(proc.returncode, helpers.USAGE_EXIT,
                         proc.stdout + proc.stderr)

    def test_missing_repo_flag_exits_2(self):
        proc = helpers.run_cli([
            "investigate", "--ticket", self.ticket_json,
            "--out", os.path.join(self.tmp, "o", "investigation.md")])
        self.assertEqual(proc.returncode, helpers.USAGE_EXIT,
                         proc.stdout + proc.stderr)


if __name__ == "__main__":
    unittest.main()
