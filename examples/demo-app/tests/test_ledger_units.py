"""In-process unit tests for the demo ledger app.

These exercise the code by import (not via subprocess) so that the
factory's stdlib `trace` coverage measurement can see the executed lines.
"""

import io
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import ledger


class LedgerUnitsTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self._old = os.environ.get("LEDGER_FILE")
        os.environ["LEDGER_FILE"] = str(Path(self.tmp.name) / "ledger.json")

    def tearDown(self):
        if self._old is None:
            os.environ.pop("LEDGER_FILE", None)
        else:
            os.environ["LEDGER_FILE"] = self._old
        self.tmp.cleanup()

    def test_add_list_total_in_process(self):
        self.assertEqual(ledger.cmd_add(12.5, "coffee"), 0)
        self.assertEqual(ledger.cmd_add(5.0, "tea"), 0)
        buf = io.StringIO()
        with redirect_stdout(buf):
            self.assertEqual(ledger.cmd_list(), 0)
        self.assertIn("coffee: 12.50", buf.getvalue())
        buf = io.StringIO()
        with redirect_stdout(buf):
            self.assertEqual(ledger.cmd_total(), 0)
        self.assertIn("total: 17.50", buf.getvalue())

    def test_empty_list_and_total(self):
        buf = io.StringIO()
        with redirect_stdout(buf):
            self.assertEqual(ledger.cmd_list(), 0)
        self.assertIn("no entries", buf.getvalue())
        buf = io.StringIO()
        with redirect_stdout(buf):
            self.assertEqual(ledger.cmd_total(), 0)
        self.assertIn("total: 0.00", buf.getvalue())

    def test_main_dispatch(self):
        self.assertEqual(ledger.main(["add", "--amount", "3", "--label", "x"]), 0)
        buf = io.StringIO()
        with redirect_stdout(buf):
            self.assertEqual(ledger.main(["list"]), 0)
        self.assertIn("x: 3.00", buf.getvalue())
        buf = io.StringIO()
        with redirect_stdout(buf):
            self.assertEqual(ledger.main(["total"]), 0)
        self.assertIn("total: 3.00", buf.getvalue())

    def test_load_entries_bad_json(self):
        Path(os.environ["LEDGER_FILE"]).write_text("{not json", encoding="utf-8")
        with self.assertRaises(ledger.LedgerError):
            ledger.load_entries()

    def test_load_entries_not_a_list(self):
        Path(os.environ["LEDGER_FILE"]).write_text('{"a": 1}', encoding="utf-8")
        with self.assertRaises(ledger.LedgerError):
            ledger.load_entries()

    def test_corrupt_ledger_not_overwritten_on_add(self):
        path = Path(os.environ["LEDGER_FILE"])
        path.write_text("{not json", encoding="utf-8")
        with self.assertRaises(ledger.LedgerError):
            ledger.cmd_add(9.99, "should-not-save")
        self.assertEqual(path.read_text(encoding="utf-8"), "{not json")
        buf = io.StringIO()
        with redirect_stderr(buf):
            self.assertEqual(
                ledger.main(["add", "--amount", "9.99", "--label", "x"]), 1
            )
        self.assertIn("error:", buf.getvalue())
        self.assertEqual(path.read_text(encoding="utf-8"), "{not json")


if __name__ == "__main__":
    unittest.main()
