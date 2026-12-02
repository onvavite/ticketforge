"""Tests for `ticketforge implement` and `ticketforge testgen`.

Contract:
- `implement --ticket <ticket.json> --plan <plan.md> --target <path>`
  applies the plan to the target and produces a REAL diff (files change).
- `testgen --ticket <ticket.json> --target <path>` writes
  `<target>/tests/test_<ticket-id>.py` covering the new behaviour.
  (No --plan, no --out: testgen reads the ticket only.)
"""

import os
import subprocess
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import helpers


def _pipeline_upto_plan(tmp, **ticket_kwargs):
    """Run intake + investigate + plan; return (ticket.json, plan.md, target)."""
    ticket = helpers.make_ticket(tmp, **ticket_kwargs)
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
    plan = os.path.join(tmp, "plan-out", "plan.md")
    proc = helpers.run_cli([
        "plan", "--ticket", ticket_json,
        "--investigation", inv, "--out", plan])
    assert proc.returncode == 0, proc.stderr
    return ticket_json, plan, target


def _snapshot(directory):
    snap = {}
    for root, _dirs, files in os.walk(directory):
        for name in files:
            path = os.path.join(root, name)
            with open(path, "rb") as fh:
                snap[os.path.relpath(path, directory)] = fh.read()
    return snap


class TestImplementNominal(unittest.TestCase):
    def setUp(self):
        self.tmp = helpers.tmpdir(self)
        self.ticket_json, self.plan, self.target = _pipeline_upto_plan(self.tmp)

    def test_implement_exits_0(self):
        proc = helpers.run_cli([
            "implement", "--ticket", self.ticket_json,
            "--plan", self.plan, "--target", self.target])
        self.assertEqual(proc.returncode, 0, proc.stderr)

    def test_implement_produces_real_diff(self):
        before = _snapshot(self.target)
        proc = helpers.run_cli([
            "implement", "--ticket", self.ticket_json,
            "--plan", self.plan, "--target", self.target])
        self.assertEqual(proc.returncode, 0, proc.stderr)
        after = _snapshot(self.target)
        changed = [k for k in set(before) | set(after)
                   if before.get(k) != after.get(k)]
        self.assertTrue(changed,
                        "implement exited 0 but changed no file in target")

    def test_implement_adds_average_function(self):
        proc = helpers.run_cli([
            "implement", "--ticket", self.ticket_json,
            "--plan", self.plan, "--target", self.target])
        self.assertEqual(proc.returncode, 0, proc.stderr)
        with open(os.path.join(self.target, "calc.py")) as fh:
            code = fh.read()
        self.assertIn("def average(values):", code)
        self.assertIn("return sum(values) / len(values)", code)

    def test_implemented_code_still_imports(self):
        proc = helpers.run_cli([
            "implement", "--ticket", self.ticket_json,
            "--plan", self.plan, "--target", self.target])
        self.assertEqual(proc.returncode, 0, proc.stderr)
        # Every .py file in the target must at least compile.
        for root, _dirs, files in os.walk(self.target):
            for name in files:
                if name.endswith(".py"):
                    path = os.path.join(root, name)
                    result = subprocess.run(
                        [sys.executable, "-m", "py_compile", path],
                        capture_output=True, text=True, check=False)
                    self.assertEqual(result.returncode, 0,
                                     f"py_compile failed on {path}:\n{result.stderr}")

    def test_implement_does_not_touch_files_outside_target(self):
        sentinel = helpers.write(
            os.path.join(self.tmp, "outside.txt"), "do not touch")
        proc = helpers.run_cli([
            "implement", "--ticket", self.ticket_json,
            "--plan", self.plan, "--target", self.target])
        self.assertEqual(proc.returncode, 0, proc.stderr)
        with open(sentinel) as fh:
            self.assertEqual(fh.read(), "do not touch")


class TestImplementErrors(unittest.TestCase):
    def setUp(self):
        self.tmp = helpers.tmpdir(self)
        self.ticket_json, self.plan, self.target = _pipeline_upto_plan(self.tmp)

    def test_missing_plan_exits_2(self):
        proc = helpers.run_cli([
            "implement", "--ticket", self.ticket_json,
            "--plan", os.path.join(self.tmp, "nope.md"),
            "--target", self.target])
        self.assertEqual(proc.returncode, helpers.USAGE_EXIT,
                         proc.stdout + proc.stderr)

    def test_missing_target_exits_2(self):
        proc = helpers.run_cli([
            "implement", "--ticket", self.ticket_json,
            "--plan", self.plan,
            "--target", os.path.join(self.tmp, "no-such-target")])
        self.assertEqual(proc.returncode, helpers.USAGE_EXIT,
                         proc.stdout + proc.stderr)

    def test_missing_ticket_exits_2(self):
        proc = helpers.run_cli([
            "implement", "--ticket", os.path.join(self.tmp, "nope.json"),
            "--plan", self.plan, "--target", self.target])
        self.assertEqual(proc.returncode, helpers.USAGE_EXIT,
                         proc.stdout + proc.stderr)

    def test_unsupported_change_type_exits_2(self):
        ticket_json, plan, target = _pipeline_upto_plan(
            os.path.join(self.tmp, "other"), change_type="frobnicate")
        proc = helpers.run_cli([
            "implement", "--ticket", ticket_json,
            "--plan", plan, "--target", target])
        self.assertEqual(proc.returncode, helpers.USAGE_EXIT,
                         proc.stdout + proc.stderr)

    def test_implement_twice_exits_1(self):
        first = helpers.run_cli([
            "implement", "--ticket", self.ticket_json,
            "--plan", self.plan, "--target", self.target])
        self.assertEqual(first.returncode, 0, first.stderr)
        second = helpers.run_cli([
            "implement", "--ticket", self.ticket_json,
            "--plan", self.plan, "--target", self.target])
        self.assertEqual(second.returncode, helpers.FAILURE_EXIT,
                         f"re-applying the same change must fail: {second.stdout + second.stderr}")

    def test_failed_implement_changes_nothing(self):
        before = _snapshot(self.target)
        proc = helpers.run_cli([
            "implement", "--ticket", self.ticket_json,
            "--plan", os.path.join(self.tmp, "nope.md"),
            "--target", self.target])
        self.assertNotEqual(proc.returncode, 0)
        self.assertEqual(before, _snapshot(self.target),
                         "failed implement must leave target untouched")


class TestTestgenNominal(unittest.TestCase):
    def setUp(self):
        self.tmp = helpers.tmpdir(self)
        self.ticket_json, self.plan, self.target = _pipeline_upto_plan(self.tmp)
        proc = helpers.run_cli([
            "implement", "--ticket", self.ticket_json,
            "--plan", self.plan, "--target", self.target])
        assert proc.returncode == 0, proc.stderr

    def test_testgen_writes_test_file(self):
        proc = helpers.run_cli([
            "testgen", "--ticket", self.ticket_json, "--target", self.target])
        self.assertEqual(proc.returncode, 0, proc.stderr)
        dest = os.path.join(self.target, "tests", "test_tf_test_001.py")
        self.assertTrue(os.path.isfile(dest),
                        "testgen produced no tests/test_tf_test_001.py")

    def test_generated_tests_reference_average(self):
        proc = helpers.run_cli([
            "testgen", "--ticket", self.ticket_json, "--target", self.target])
        self.assertEqual(proc.returncode, 0, proc.stderr)
        with open(os.path.join(self.target, "tests", "test_tf_test_001.py")) as fh:
            text = fh.read()
        self.assertIn("average", text)

    def test_generated_tests_pass(self):
        proc = helpers.run_cli([
            "testgen", "--ticket", self.ticket_json, "--target", self.target])
        self.assertEqual(proc.returncode, 0, proc.stderr)
        result = subprocess.run(
            [sys.executable, "-m", "unittest", "discover",
             "-s", "tests", "-t", ".", "-v"],
            cwd=self.target, capture_output=True, text=True, timeout=120,
            check=False)
        self.assertEqual(result.returncode, 0,
                         f"generated tests fail:\n{result.stdout}\n{result.stderr}")

    def test_testgen_refuses_to_overwrite(self):
        first = helpers.run_cli([
            "testgen", "--ticket", self.ticket_json, "--target", self.target])
        self.assertEqual(first.returncode, 0, first.stderr)
        second = helpers.run_cli([
            "testgen", "--ticket", self.ticket_json, "--target", self.target])
        self.assertEqual(second.returncode, helpers.USAGE_EXIT,
                         f"testgen must refuse to overwrite: {second.stdout + second.stderr}")


class TestTestgenErrors(unittest.TestCase):
    def setUp(self):
        self.tmp = helpers.tmpdir(self)
        self.ticket_json, self.plan, self.target = _pipeline_upto_plan(self.tmp)

    def test_missing_target_exits_2(self):
        proc = helpers.run_cli([
            "testgen", "--ticket", self.ticket_json,
            "--target", os.path.join(self.tmp, "no-such-target")])
        self.assertEqual(proc.returncode, helpers.USAGE_EXIT,
                         proc.stdout + proc.stderr)

    def test_missing_ticket_exits_2(self):
        proc = helpers.run_cli([
            "testgen", "--ticket", os.path.join(self.tmp, "nope.json"),
            "--target", self.target])
        self.assertEqual(proc.returncode, helpers.USAGE_EXIT,
                         proc.stdout + proc.stderr)

    def test_unsupported_change_type_exits_2(self):
        ticket_json, _plan, target = _pipeline_upto_plan(
            os.path.join(self.tmp, "other"), change_type="frobnicate")
        proc = helpers.run_cli([
            "testgen", "--ticket", ticket_json, "--target", target])
        self.assertEqual(proc.returncode, helpers.USAGE_EXIT,
                         proc.stdout + proc.stderr)


if __name__ == "__main__":
    unittest.main()
