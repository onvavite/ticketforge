"""Tests for the demo ledger app."""

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent.parent


class LedgerTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.env = dict(os.environ, LEDGER_FILE=str(Path(self.tmp.name) / "ledger.json"))

    def tearDown(self):
        self.tmp.cleanup()

    def run_ledger(self, *args):
        return subprocess.run(
            [sys.executable, "ledger.py", *args],
            cwd=str(APP_DIR), env=self.env, capture_output=True, text=True, timeout=60,
            check=False,
        )

    def test_add_then_list(self):
        proc = self.run_ledger("add", "--amount", "12.5", "--label", "coffee")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        proc = self.run_ledger("list")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("coffee: 12.50", proc.stdout)

    def test_total(self):
        self.run_ledger("add", "--amount", "10", "--label", "a")
        self.run_ledger("add", "--amount", "5", "--label", "b")
        proc = self.run_ledger("total")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("total: 15.00", proc.stdout)

    def test_empty_list(self):
        proc = self.run_ledger("list")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("no entries", proc.stdout)


if __name__ == "__main__":
    unittest.main()
