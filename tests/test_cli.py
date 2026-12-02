"""Tests for the command line interface, driven through ``subprocess``.

Every test launches a real interpreter (``python -m ticketforge ...``) from the
project root, so the asserted exit codes are the ones a user sees in a shell.
The working directories are created with :mod:`tempfile`: no test ever writes
inside the repository, and only the standard library is used.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Sequence

from tests import DEMO_APP, EXAMPLES, PROJECT_ROOT

#: Every sub-command of the CLI, in the order they appear in ``--help``.
SUBCOMMANDS: tuple[str, ...] = (
    "intake",
    "investigate",
    "plan",
    "implement",
    "testgen",
    "review",
    "gate",
    "pr",
    "resolve",
    "monitor",
    "run",
)

EXIT_OK = 0
EXIT_ERROR = 1
EXIT_USAGE = 2
EXIT_GATE_REFUSED = 3


class CliTestCase(unittest.TestCase):
    """Base class running the CLI in a subprocess with a disposable workdir."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="ticketforge-cli-")
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.workdir = self.root / "work"

    def run_cli(self, args: Sequence[str], *, cwd: Path = PROJECT_ROOT) -> subprocess.CompletedProcess[str]:
        """Run ``python -m ticketforge <args>`` and return the completed process."""
        env = dict(os.environ)
        env["PYTHONPATH"] = os.pathsep.join(
            part for part in (str(PROJECT_ROOT), env.get("PYTHONPATH", "")) if part
        )
        # ``python -m`` puts the current directory on ``sys.path``, so running
        # from the project root is enough: no PYTHONPATH juggling needed.
        return subprocess.run(  # noqa: S603 - fixed argv, no shell
            [sys.executable, "-m", "ticketforge", *args],
            cwd=str(cwd),
            env=env,
            capture_output=True,
            text=True,
            timeout=300.0,
        )

    def run_json(self, args: Sequence[str], *, cwd: Path = PROJECT_ROOT) -> tuple[int, dict]:
        """Run the CLI with ``--json`` and return its exit code and payload."""
        result = self.run_cli([*args, "--json"], cwd=cwd)
        try:
            payload = json.loads(result.stdout)
        except json.JSONDecodeError:  # pragma: no cover - reported by the caller
            payload = {}
        return result.returncode, payload


class GlobalOptionTests(CliTestCase):
    """``--help`` and ``--version`` are documented and answer 0."""

    def test_help_exits_zero(self) -> None:
        result = self.run_cli(["--help"])
        self.assertEqual(result.returncode, EXIT_OK)
        self.assertIn("usage", result.stdout.lower())
        for command in SUBCOMMANDS:
            self.assertIn(command, result.stdout)

    def test_version_exits_zero(self) -> None:
        result = self.run_cli(["--version"])
        self.assertEqual(result.returncode, EXIT_OK)
        self.assertIn("ticketforge", result.stdout)

    def test_the_help_documents_the_exit_codes(self) -> None:
        result = self.run_cli(["--help"])
        self.assertIn("0 ok", result.stdout)
        self.assertIn("2 usage", result.stdout)
        self.assertIn("3 quality gate refused", result.stdout)

    def test_an_unknown_command_exits_two(self) -> None:
        result = self.run_cli(["frobnicate"])
        self.assertEqual(result.returncode, EXIT_USAGE)
        self.assertIn("invalid choice", result.stderr.lower())

    def test_no_command_exits_two(self) -> None:
        self.assertEqual(self.run_cli([]).returncode, EXIT_USAGE)

    def test_run_without_ticket_exits_two(self) -> None:
        result = self.run_cli(["run", "--repo", str(DEMO_APP), "--workdir", str(self.workdir)])
        self.assertEqual(result.returncode, EXIT_USAGE)
        self.assertIn("--ticket", result.stderr)

    def test_intake_without_ticket_exits_two(self) -> None:
        result = self.run_cli(["intake", "--workdir", str(self.workdir)])
        self.assertEqual(result.returncode, EXIT_USAGE)
        self.assertIn("--ticket", result.stderr)


class SubcommandHelpTests(CliTestCase):
    """Every sub-command answers ``--help`` with exit code 0."""

    def test_every_subcommand_accepts_help(self) -> None:
        for command in SUBCOMMANDS:
            with self.subTest(command=command):
                result = self.run_cli([command, "--help"])
                self.assertEqual(result.returncode, EXIT_OK)
                self.assertIn("usage", result.stdout.lower())

    def test_the_workdir_option_is_documented_by_every_subcommand(self) -> None:
        for command in SUBCOMMANDS:
            with self.subTest(command=command):
                result = self.run_cli([command, "--help"])
                self.assertIn("--workdir", result.stdout)

    def test_every_subcommand_is_listed_in_the_epilog_free_usage(self) -> None:
        result = self.run_cli(["--help"])
        for command in SUBCOMMANDS:
            with self.subTest(command=command):
                self.assertIn(command, result.stdout.split("positional arguments")[-1])


class WorkdirTests(CliTestCase):
    """The artifacts land in the working directory selected with ``--workdir``."""

    def test_intake_writes_ticket_json(self) -> None:
        result = self.run_cli(
            ["intake", "--ticket", str(EXAMPLES / "001-bug-login.json"), "--workdir", str(self.workdir)]
        )
        self.assertEqual(result.returncode, EXIT_OK)
        artifact = self.workdir / "ticket.json"
        self.assertTrue(artifact.is_file())
        self.assertIn("001", json.loads(artifact.read_text(encoding="utf-8"))["id"])

    def test_a_stage_command_fails_cleanly_on_a_missing_artifact(self) -> None:
        # ``gate`` needs a ticket: without one the CLI answers a usage error (2),
        # never a traceback and never a silent success.
        result = self.run_cli(["gate", "--workdir", str(self.workdir)])
        self.assertEqual(result.returncode, EXIT_USAGE)
        self.assertIn("ticket", result.stderr.lower())
        self.assertNotIn("Traceback", result.stderr)

    def test_monitor_reports_a_missing_delivery(self) -> None:
        result = self.run_cli(["monitor", "--workdir", str(self.workdir)])
        self.assertEqual(result.returncode, EXIT_ERROR)
        self.assertIn("artifacts_present", result.stdout)

    def test_the_json_flag_prints_one_object(self) -> None:
        code, payload = self.run_json(
            ["intake", "--ticket", str(EXAMPLES / "002-feature-export.json"), "--workdir", str(self.workdir)]
        )
        self.assertEqual(code, EXIT_OK)
        # ``kind`` is derived from the labels, so it is not serialised: the
        # payload carries the labels the kind is computed from.
        self.assertIn("feature", payload["ticket"]["labels"])

    def test_a_ticket_can_be_given_inline(self) -> None:
        code, payload = self.run_json(
            [
                "intake",
                "--ticket",
                "# Fix the thing\n\n- labels: bug\n\nThe thing is broken and needs a repair.\n",
                "--workdir",
                str(self.workdir),
            ]
        )
        self.assertEqual(code, EXIT_OK)
        self.assertIn("bug", payload["ticket"]["labels"])

    def test_an_invalid_ticket_returns_one(self) -> None:
        result = self.run_cli(["intake", "--ticket", "not a ticket at all", "--workdir", str(self.workdir)])
        self.assertEqual(result.returncode, EXIT_ERROR)
        self.assertIn("error", result.stderr.lower())


class FullRunTests(CliTestCase):
    """The ``run`` command chains the ten stages on an example ticket."""

    def test_a_full_run_reaches_the_gate(self) -> None:
        result = self.run_cli(
            [
                "run",
                "--ticket",
                str(EXAMPLES / "001-bug-login.json"),
                "--repo",
                str(DEMO_APP),
                "--workdir",
                str(self.workdir),
            ]
        )
        self.assertEqual(result.returncode, EXIT_OK)
        self.assertNotIn("Traceback", result.stderr)
        self.assertIn("gate PASS", result.stdout)
        self.assertTrue((self.workdir / "pipeline_report.json").is_file())
        self.assertTrue((self.workdir / "qodo_handoff.md").is_file())
        payload = json.loads((self.workdir / "pipeline_report.json").read_text(encoding="utf-8"))
        self.assertEqual(len(payload["stages"]), 10)
        self.assertEqual([stage["name"] for stage in payload["stages"]][0], "intake")

    def test_run_with_a_missing_repository_returns_one(self) -> None:
        result = self.run_cli(
            [
                "run",
                "--ticket",
                str(EXAMPLES / "001-bug-login.json"),
                "--repo",
                str(self.root / "absent"),
                "--workdir",
                str(self.workdir),
            ]
        )
        self.assertEqual(result.returncode, EXIT_ERROR)
        self.assertIn("repository", result.stderr.lower())


if __name__ == "__main__":  # pragma: no cover
    unittest.main()