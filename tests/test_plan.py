"""Tests for `ticketforge plan`.

Contract: `plan --ticket <ticket.json> --investigation <investigation.md>
--out <plan.md>` writes `plan.md` with concrete implementation steps.
``--out`` is a FILE path, not a directory.
"""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import helpers


def _pipeline_upto_investigation(tmp):
    """Run intake + investigate; return (ticket.json, investigation.md)."""
    ticket = helpers.make_ticket(tmp)
    out = os.path.join(tmp, "intake-out")
    proc = helpers.run_cli(["intake", ticket, "--out", out])
    assert proc.returncode == 0, proc.stderr
    ticket_json = os.path.join(out, "ticket.json")
    target = helpers.make_target(os.path.join(tmp, "target"))
    inv = os.path.join(tmp, "inv-out", "investigation.md")
    proc = helpers.run_cli([
        "investigate", "--ticket", ticket_json,
        "--repo", target, "--out", inv])
    assert proc.returncode == 0, proc.stderr
    return ticket_json, inv


class TestPlanNominal(unittest.TestCase):
    def setUp(self):
        self.tmp = helpers.tmpdir(self)
        self.ticket_json, self.investigation = _pipeline_upto_investigation(self.tmp)

    def _plan(self, name="plan.md"):
        out = os.path.join(self.tmp, "plan-out", name)
        proc = helpers.run_cli([
            "plan", "--ticket", self.ticket_json,
            "--investigation", self.investigation, "--out", out])
        return proc, out

    def test_plan_md_created(self):
        proc, path = self._plan()
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertTrue(os.path.isfile(path))

    def test_plan_has_concrete_steps(self):
        proc, path = self._plan()
        self.assertEqual(proc.returncode, 0, proc.stderr)
        with open(path) as fh:
            text = fh.read()
        self.assertGreater(len(text.strip()), 50)
        # Steps reference the work (the function / the file), not just the title.
        self.assertTrue(
            "average" in text.lower() or "calc" in text.lower(),
            f"plan.md does not reference the work:\n{text[:500]}")

    def test_plan_lists_files_to_change(self):
        proc, path = self._plan()
        self.assertEqual(proc.returncode, 0, proc.stderr)
        with open(path) as fh:
            text = fh.read()
        self.assertIn("calc.py", text)

    def test_plan_covers_acceptance_criteria(self):
        proc, path = self._plan()
        self.assertEqual(proc.returncode, 0, proc.stderr)
        with open(path) as fh:
            text = fh.read()
        self.assertIn("average([2, 4]) returns 3.0", text)

    def test_plan_is_deterministic_across_runs(self):
        proc1, path1 = self._plan("plan-1.md")
        proc2, path2 = self._plan("plan-2.md")
        self.assertEqual(proc1.returncode, 0, proc1.stderr)
        self.assertEqual(proc2.returncode, 0, proc2.stderr)
        with open(path1) as fh:
            text1 = fh.read()
        with open(path2) as fh:
            text2 = fh.read()
        self.assertEqual(text1, text2, "plan output is not deterministic")


class TestPlanErrors(unittest.TestCase):
    def setUp(self):
        self.tmp = helpers.tmpdir(self)
        self.ticket_json, self.investigation = _pipeline_upto_investigation(self.tmp)

    def test_missing_investigation_exits_2(self):
        proc = helpers.run_cli([
            "plan", "--ticket", self.ticket_json,
            "--investigation", os.path.join(self.tmp, "nope.md"),
            "--out", os.path.join(self.tmp, "o", "plan.md")])
        self.assertEqual(proc.returncode, helpers.USAGE_EXIT,
                         proc.stdout + proc.stderr)

    def test_missing_ticket_exits_2(self):
        proc = helpers.run_cli([
            "plan", "--ticket", os.path.join(self.tmp, "nope.json"),
            "--investigation", self.investigation,
            "--out", os.path.join(self.tmp, "o", "plan.md")])
        self.assertEqual(proc.returncode, helpers.USAGE_EXIT,
                         proc.stdout + proc.stderr)

    def test_missing_investigation_flag_exits_2(self):
        proc = helpers.run_cli([
            "plan", "--ticket", self.ticket_json,
            "--out", os.path.join(self.tmp, "o", "plan.md")])
        self.assertEqual(proc.returncode, helpers.USAGE_EXIT,
                         proc.stdout + proc.stderr)

    def test_empty_investigation_still_plans_with_tbd_target(self):
        # Verified lenient behaviour: an empty investigation is not an
        # error — with no target_file in the ticket and no ranked file,
        # the plan is produced with target "TBD".
        ticket_md = helpers.write(
            os.path.join(self.tmp, "no-target-ticket.md"),
            "---\n"
            "id: TF-NOTARGET-001\n"
            "title: Add average helper to calculator\n"
            "change_type: add-function\n"
            "function_name: average\n"
            "acceptance_criteria:\n"
            '  - "average([2, 4]) returns 3.0"\n'
            "---\n\nAdd an average helper.\n")
        out_dir = os.path.join(self.tmp, "intake-nt")
        proc = helpers.run_cli(["intake", ticket_md, "--out", out_dir])
        self.assertEqual(proc.returncode, 0, proc.stderr)
        ticket_json = os.path.join(out_dir, "ticket.json")
        empty = helpers.write(os.path.join(self.tmp, "empty-inv.md"), "")
        out = os.path.join(self.tmp, "o", "plan.md")
        proc = helpers.run_cli([
            "plan", "--ticket", ticket_json,
            "--investigation", empty, "--out", out])
        self.assertEqual(proc.returncode, 0, proc.stderr)
        with open(out) as fh:
            text = fh.read()
        self.assertIn("TBD", text)


if __name__ == "__main__":
    unittest.main()
