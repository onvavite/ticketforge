"""End-to-end tests for the TicketForge pipeline (stdlib unittest only).

Each test runs the real CLI (`python -m ticketforge ...`) against a
disposable copy of the demo app, so a green run proves the contract.
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEMO = ROOT / "examples" / "demo-app"
TICKET = ROOT / "examples" / "demo-ticket.md"
BAD_TICKET = ROOT / "examples" / "demo-ticket-bad.md"


def run_tf(*args, cwd=None):
    env = dict(os.environ, PYTHONPATH=str(ROOT))
    return subprocess.run(
        [sys.executable, "-m", "ticketforge", *args],
        cwd=str(cwd or ROOT), env=env, capture_output=True, text=True, timeout=300,
        check=False,
    )


class PipelineTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.work = Path(self.tmp.name)
        self.target = self.work / "demo-app"
        shutil.copytree(DEMO, self.target)
        (self.target / "ledger.json").unlink(missing_ok=True)

    def tearDown(self):
        self.tmp.cleanup()

    def test_intake_valid_and_invalid(self):
        proc = run_tf("intake", str(TICKET), "--out", str(self.work / "in"), cwd=self.work)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        ticket = json.loads((self.work / "in" / "ticket.json").read_text())
        self.assertEqual(ticket["id"], "TF-001")
        self.assertEqual(len(ticket["acceptance_criteria"]), 3)
        proc = run_tf("intake", str(BAD_TICKET), "--out", str(self.work / "bad"), cwd=self.work)
        self.assertEqual(proc.returncode, 2, "invalid ticket must exit 2")

    def test_full_run_gate_pass(self):
        """`ticketforge run` on TF-001 must implement --json, pass tests, pass gate."""
        proc = run_tf("run", str(TICKET), "--target", str(self.target),
                      "--out", str(self.work / "run"), cwd=self.work)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        run_dir = self.work / "run"
        for name in ("ticket.json", "intake.json", "investigation.md", "investigation.json",
                     "plan.md", "diffstat.txt", "tests.xml", "review.json",
                     "resolution.md", "gate-verdict.json", "gate.json",
                     "monitor-report.json", "run.json", "run-report.md"):
            self.assertTrue((run_dir / name).is_file(), f"missing run artifact: {name}")
        manifest = json.loads((run_dir / "run.json").read_text())
        self.assertEqual(manifest["ticket"], "TF-001")
        self.assertEqual(manifest["gate"], "PASS")
        verdict = json.loads((run_dir / "gate-verdict.json").read_text())
        self.assertTrue(verdict["pass"], verdict)
        self.assertGreaterEqual(verdict["coverage"], 0.80)
        # the flag really works on the target
        env = dict(os.environ, LEDGER_FILE=str(self.work / "ledger.json"))
        subprocess.run([sys.executable, "ledger.py", "add", "--amount", "7",
                        "--label", "tea"], cwd=self.target, env=env, check=True,
                       capture_output=True, timeout=60)
        proc = subprocess.run([sys.executable, "ledger.py", "list", "--json"],
                              cwd=self.target, env=env, capture_output=True,
                              text=True, timeout=60, check=False)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        data = json.loads(proc.stdout)
        self.assertEqual(data[0]["label"], "tea")
        # generated test file exists
        self.assertTrue((self.target / "tests" / "test_tf_001.py").is_file())
        # review report carries the ticket source (J12)
        review = json.loads((run_dir / "review.json").read_text())
        self.assertEqual(review["ticket"]["id"], "TF-001")

    def test_gate_refuses(self):
        review = {"ticket": {"id": "TF-X", "title": "x"},
                  "findings": [{"severity": "High", "file": "a.py", "line": 1,
                                "message": "hardcoded secret", "valid": True}],
                  "summary": {"open_valid_high_medium": 1}}
        rp = self.work / "review.json"
        rp.write_text(json.dumps(review))
        proc = run_tf("gate", "--review", str(rp), "--tests-pass", "true",
                      "--coverage", "0.95", "--out", str(self.work / "v.json"), cwd=self.work)
        self.assertEqual(proc.returncode, 3, "open High finding must refuse the gate (exit 3)")
        verdict = json.loads((self.work / "v.json").read_text())
        self.assertFalse(verdict["pass"])

    def test_gate_passes_when_clean(self):
        review = {"ticket": {"id": "TF-X", "title": "x"}, "findings": [],
                  "summary": {"open_valid_high_medium": 0}}
        rp = self.work / "review.json"
        rp.write_text(json.dumps(review))
        proc = run_tf("gate", "--review", str(rp), "--tests-pass", "true",
                      "--coverage", "0.80", "--out", str(self.work / "v.json"), cwd=self.work)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)

    def test_resolve_fixes_secret_and_todo(self):
        ledger = self.target / "ledger.py"
        text = ledger.read_text()
        ledger.write_text(text + '\napi_key = "sk-live-0123456789abcdef"\n# TODO: remove this\n')
        ticket = {"id": "TF-001", "title": "t", "source": "ticket.json"}
        from ticketforge.review import review_target
        report = review_target(self.target, ticket)
        rp = self.work / "review.json"
        rp.write_text(json.dumps(report))
        self.assertGreater(report["summary"]["open_valid_high_medium"], 0)
        proc = run_tf("resolve", "--review", str(rp), "--target", str(self.target),
                      "--out", str(self.work / "resolution.md"), cwd=self.work)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertNotIn("sk-live-0123456789abcdef", ledger.read_text())
        self.assertNotIn("TODO", ledger.read_text())
        self.assertTrue((self.work / "resolution.md").is_file())

    def test_cli_alias_module(self):
        """`python -m ticketforge.cli` dispatches exactly like `python -m ticketforge`."""
        env = dict(os.environ, PYTHONPATH=str(ROOT))
        proc = subprocess.run(
            [sys.executable, "-m", "ticketforge.cli", "intake", str(TICKET),
             "--out", str(self.work / "cli-in")],
            cwd=str(self.work), env=env, capture_output=True, text=True, timeout=120,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertTrue((self.work / "cli-in" / "ticket.json").is_file())

    def test_dry_run_writes_nothing_to_target(self):
        before = (self.target / "ledger.py").read_text()
        proc = run_tf("run", str(TICKET), "--target", str(self.target),
                      "--out", str(self.work / "dry"), "--dry-run", cwd=self.work)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertEqual((self.target / "ledger.py").read_text(), before)
        self.assertTrue((self.work / "dry" / "plan.md").is_file())
        self.assertFalse((self.work / "dry" / "gate-verdict.json").exists())
        manifest = json.loads((self.work / "dry" / "run.json").read_text())
        self.assertIsNone(manifest["gate"])

    def test_gate_run_mode_recomputes(self):
        proc = run_tf("run", str(TICKET), "--target", str(self.target), cwd=self.work)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        run_dirs = sorted((self.work / "evidence" / "runs").iterdir())
        self.assertEqual(len(run_dirs), 1)
        run_id = run_dirs[0].name
        proc = run_tf("gate", "--run", run_id, cwd=self.work)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("PASS", proc.stdout)

    def test_other_change_types_gate_pass(self):
        """add-function (TF-002) and add-validation (TF-003) also reach gate PASS."""
        for ticket_md in ("demo-ticket-add-function.md", "demo-ticket-add-validation.md"):
            with self.subTest(ticket=ticket_md):
                stem = ticket_md.split("-")[-1].split(".")[0]  # function / validation
                target = self.work / ("t-" + stem)
                shutil.copytree(DEMO, target)
                proc = run_tf("run", str(ROOT / "examples" / ticket_md),
                              "--target", str(target),
                              "--out", str(self.work / ("run-" + stem)), cwd=self.work)
                self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)

    def test_monitor_once_flag(self):
        proc = run_tf("monitor", "--once", "--target", str(self.target),
                      "--out", str(self.work / "m.json"), cwd=self.work)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)

    def test_monitor_ok(self):
        proc = run_tf("monitor", "--target", str(self.target),
                      "--out", str(self.work / "monitor-report.json"), cwd=self.work)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        report = json.loads((self.work / "monitor-report.json").read_text())
        self.assertEqual(report["status"], "ok")
        self.assertTrue(report["dry_run"]["all_ok"])


if __name__ == "__main__":
    unittest.main()
