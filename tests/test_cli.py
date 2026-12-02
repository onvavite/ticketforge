"""Tests for the TicketForge CLI surface itself and the full `run`.

Contract:
- entry point `python -m ticketforge <command>`;
- exit 0 success, 2 usage / invalid input, 1 failure, 3 gate refused.
- `run <ticket.md> --target <path> [--out <run-dir>]` executes the
  whole factory: intake -> investigate -> plan -> implement -> testgen
  -> tests + coverage -> review -> resolve -> gate -> monitor, with
  evidence artifacts in the run dir. Exit 0 iff the gate passes.
"""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import helpers

EXPECTED_COMMANDS = (
    "intake", "investigate", "plan", "implement", "testgen",
    "review", "resolve", "gate", "pr", "monitor", "run",
)

RUN_ARTIFACTS = (
    "ticket.json", "intake.json", "investigation.md", "investigation.json",
    "plan.md", "diffstat.txt", "tests.xml", "review.json",
    "resolution.md", "gate-verdict.json", "gate.json",
    "monitor-report.json", "run.json", "run-report.md",
)


class TestCliSurface(unittest.TestCase):
    def test_no_args_exits_2(self):
        proc = helpers.run_cli([])
        self.assertEqual(proc.returncode, helpers.USAGE_EXIT,
                         proc.stdout + proc.stderr)

    def test_unknown_command_exits_2(self):
        proc = helpers.run_cli(["frobnicate"])
        self.assertEqual(proc.returncode, helpers.USAGE_EXIT,
                         proc.stdout + proc.stderr)

    def test_help_exits_0(self):
        proc = helpers.run_cli(["--help"])
        self.assertEqual(proc.returncode, 0, proc.stderr)

    def test_help_lists_commands(self):
        proc = helpers.run_cli(["--help"])
        blob = (proc.stdout + proc.stderr).lower()
        for cmd in EXPECTED_COMMANDS:
            self.assertIn(cmd, blob, f"--help does not mention {cmd!r}")

    def test_subcommand_help_exits_0(self):
        for cmd in EXPECTED_COMMANDS:
            with self.subTest(command=cmd):
                proc = helpers.run_cli([cmd, "--help"])
                self.assertEqual(proc.returncode, 0,
                                 f"{cmd} --help failed: {proc.stderr}")

    def test_version_flag(self):
        proc = helpers.run_cli(["--version"])
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("ticketforge", proc.stdout + proc.stderr)
        self.assertIn("0.1.0", proc.stdout + proc.stderr)

    def test_cli_module_entry_point(self):
        # `python -m ticketforge.cli` is the console-script entry point
        # and must behave exactly like `python -m ticketforge`.
        proc = helpers.run_cli(["--help"], module="ticketforge.cli")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        blob = (proc.stdout + proc.stderr).lower()
        for cmd in EXPECTED_COMMANDS:
            self.assertIn(cmd, blob,
                          f"ticketforge.cli --help does not mention {cmd!r}")


class TestRunPipeline(unittest.TestCase):
    def setUp(self):
        self.tmp = helpers.tmpdir(self)
        self.ticket = helpers.make_ticket(self.tmp)
        self.target = helpers.make_target(os.path.join(self.tmp, "target"))

    def test_run_full_pipeline_end_to_end(self):
        out = os.path.join(self.tmp, "run-out")
        proc = helpers.run_cli(
            ["run", self.ticket, "--target", self.target, "--out", out],
            timeout=300)
        self.assertEqual(proc.returncode, 0,
                         f"full pipeline failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}")
        found = set(os.listdir(out))
        for name in RUN_ARTIFACTS:
            self.assertIn(name, found,
                          f"pipeline produced no {name} (found: {sorted(found)})")
        verdict = helpers.read_json(os.path.join(out, "gate-verdict.json"))
        self.assertTrue(verdict.get("pass") is True)
        self.assertGreaterEqual(verdict.get("coverage", 0.0), 0.80)
        with open(os.path.join(self.target, "calc.py")) as fh:
            code = fh.read()
        self.assertIn("def average(values):", code,
                      "full run never implemented the average function")
        manifest = helpers.read_json(os.path.join(out, "run.json"))
        self.assertEqual(manifest.get("gate"), "PASS")
        self.assertTrue(manifest.get("tests_pass") is True)

    def test_run_demo_app_tf002(self):
        # Canonical path: the repo's own demo app + add-function ticket.
        target = helpers.copy_demo_app(self.tmp)
        out = os.path.join(self.tmp, "demo-run-out")
        proc = helpers.run_cli(
            ["run", helpers.DEMO_TICKET_ADD_FUNCTION,
             "--target", target, "--out", out],
            timeout=300)
        self.assertEqual(proc.returncode, 0,
                         f"demo-app run failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}")
        verdict = helpers.read_json(os.path.join(out, "gate-verdict.json"))
        self.assertTrue(verdict.get("pass") is True)
        with open(os.path.join(target, "ledger.py")) as fh:
            code = fh.read()
        self.assertIn("def average_amount", code)

    def test_run_demo_app_tf001_add_cli_flag(self):
        # add-cli-flag change class: --json flag on `list`.
        target = helpers.copy_demo_app(self.tmp)
        out = os.path.join(self.tmp, "demo-run-flag-out")
        proc = helpers.run_cli(
            ["run", helpers.DEMO_TICKET_ADD_FLAG,
             "--target", target, "--out", out],
            timeout=300)
        self.assertEqual(proc.returncode, 0,
                         f"demo-app TF-001 run failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}")
        verdict = helpers.read_json(os.path.join(out, "gate-verdict.json"))
        self.assertTrue(verdict.get("pass") is True)
        with open(os.path.join(target, "ledger.py")) as fh:
            code = fh.read()
        self.assertIn('"--json"', code)

    def test_run_demo_app_tf003_add_validation(self):
        # add-validation change class: guard on cmd_add.
        target = helpers.copy_demo_app(self.tmp)
        out = os.path.join(self.tmp, "demo-run-val-out")
        proc = helpers.run_cli(
            ["run", helpers.DEMO_TICKET_ADD_VALIDATION,
             "--target", target, "--out", out],
            timeout=300)
        self.assertEqual(proc.returncode, 0,
                         f"demo-app TF-003 run failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}")
        verdict = helpers.read_json(os.path.join(out, "gate-verdict.json"))
        self.assertTrue(verdict.get("pass") is True)
        with open(os.path.join(target, "ledger.py")) as fh:
            code = fh.read()
        self.assertIn("amount must be positive", code)

    def test_run_create_pr_skipped_without_remote(self):
        # --create-pr on a target with no git remote: the PR step is
        # skipped (recorded in the manifest) and the run still exits 0.
        target = helpers.copy_demo_app(self.tmp)
        out = os.path.join(self.tmp, "demo-run-pr-out")
        proc = helpers.run_cli(
            ["run", helpers.DEMO_TICKET_ADD_FUNCTION,
             "--target", target, "--out", out, "--create-pr"],
            timeout=300)
        self.assertEqual(proc.returncode, 0,
                         f"run --create-pr failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}")
        manifest = helpers.read_json(os.path.join(out, "run.json"))
        self.assertIn("skipped", str(manifest.get("stages", {}).get("pr", "")))
        self.assertIsNone(manifest.get("pr"))

    def test_run_gate_refused_exits_3(self):
        # A smoke expectation that can never hold makes the generated
        # tests fail, so the gate refuses and run exits 3.
        bad = helpers.make_ticket(
            self.tmp, ticket_id="TF-BADSMOKE-001", smoke_expected="999.0",
            criteria=["average([2, 4]) returns 999.0",
                      "existing tests still pass"])
        out = os.path.join(self.tmp, "run-out-bad")
        proc = helpers.run_cli(
            ["run", bad, "--target", self.target, "--out", out],
            timeout=300)
        self.assertEqual(proc.returncode, helpers.GATE_EXIT,
                         proc.stdout + proc.stderr)
        verdict = helpers.read_json(os.path.join(out, "gate-verdict.json"))
        self.assertTrue(verdict.get("pass") is False)
        self.assertIn("tests_pass", verdict.get("reason", ""))

    def test_run_dry_run_writes_no_code(self):
        out = os.path.join(self.tmp, "run-out-dry")
        proc = helpers.run_cli(
            ["run", self.ticket, "--target", self.target,
             "--out", out, "--dry-run"],
            timeout=120)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        found = set(os.listdir(out))
        for name in ("ticket.json", "investigation.md", "plan.md", "run.json"):
            self.assertIn(name, found, f"dry run produced no {name}")
        self.assertNotIn("gate-verdict.json", found,
                         "dry run must not produce a gate verdict")
        with open(os.path.join(self.target, "calc.py")) as fh:
            code = fh.read()
        self.assertNotIn("def average", code,
                         "dry run must not modify the target")

    def test_run_invalid_ticket_exits_2(self):
        empty = helpers.write(os.path.join(self.tmp, "empty.md"), "")
        proc = helpers.run_cli(
            ["run", empty, "--target", self.target,
             "--out", os.path.join(self.tmp, "o")], timeout=120)
        self.assertEqual(proc.returncode, helpers.USAGE_EXIT,
                         proc.stdout + proc.stderr)

    def test_run_missing_target_exits_2(self):
        proc = helpers.run_cli(
            ["run", self.ticket,
             "--target", os.path.join(self.tmp, "no-such-target"),
             "--out", os.path.join(self.tmp, "o")], timeout=120)
        self.assertEqual(proc.returncode, helpers.USAGE_EXIT,
                         proc.stdout + proc.stderr)


if __name__ == "__main__":
    unittest.main()
