"""Shared helpers for the TicketForge test suite.

The suite only uses the standard library (``unittest``), so this package holds
the few things every test module needs:

* :data:`PROJECT_ROOT` -- the repository root, resolved from this file;
* :class:`TicketForgeTestCase` -- a base class that gives each test an isolated
  temporary directory, so no test ever writes inside the repository;
* :func:`run_cli` -- an in-process call of ``ticketforge.cli.main`` that returns
  the exit code (argparse's :class:`SystemExit` is converted to its code);
* :func:`ticket_file` and :func:`demo_app` -- absolute paths to the example
  tickets and to the demo repository the factory is demonstrated on.
"""

from __future__ import annotations

import contextlib
import io
import tempfile
import unittest
from pathlib import Path
from typing import Iterable, Mapping, Sequence

from ticketforge.cli import main as cli_main
from ticketforge.common import EXIT_ERROR, EXIT_USAGE

#: Repository root (the directory that holds the ``ticketforge`` package).
PROJECT_ROOT: Path = Path(__file__).resolve().parents[1]

#: Directory of the demo application the example tickets are written against.
DEMO_APP: Path = PROJECT_ROOT / "demo_app"

#: Directory holding the three example tickets.
EXAMPLES: Path = PROJECT_ROOT / "examples" / "tickets"


def ticket_file(name: str) -> Path:
    """Return the absolute path of one example ticket."""
    return EXAMPLES / name


def run_cli(argv: Iterable[str]) -> int:
    """Run the CLI in-process and return its exit code.

    ``argparse`` reports a usage error by raising :class:`SystemExit`; that is
    converted to its numeric code so a test can assert on it the same way it
    asserts on a handler's return value.  Both output streams are swallowed to
    keep the test output readable.
    """
    buffer_out, buffer_err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(buffer_out), contextlib.redirect_stderr(buffer_err):
        try:
            return int(cli_main([str(item) for item in argv]))
        except SystemExit as exc:  # argparse usage errors, ``--help``, ...
            code = exc.code
            if code is None:
                return EXIT_ERROR
            return int(code) if isinstance(code, int) else EXIT_ERROR


def run_cli_capture(argv: Iterable[str]) -> tuple[int, str]:
    """Run the CLI in-process and return its exit code plus its stdout."""
    buffer_out, buffer_err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(buffer_out), contextlib.redirect_stderr(buffer_err):
        try:
            code = int(cli_main([str(item) for item in argv]))
        except SystemExit as exc:
            code = EXIT_USAGE if exc.code is None else int(exc.code)
    return code, buffer_out.getvalue()


class TicketForgeTestCase(unittest.TestCase):
    """Base class giving every test an isolated temporary directory."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="ticketforge-test-")
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.workdir = self.root / "work"

    def make_repo(self, files: Mapping[str, str]) -> Path:
        """Materialise a small repository below the temporary directory."""
        repo = self.root / "repo-src"
        for rel, content in files.items():
            target = repo / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(content, encoding="utf-8")
        return repo

    def path(self, rel: str) -> Path:
        """Return a path inside the temporary directory."""
        return self.root / rel


def snapshot_of(path: Path) -> str:
    """Return a stable digest of a file's content (used for change checks)."""
    import hashlib

    return hashlib.sha1(Path(path).read_bytes()).hexdigest()


__all__: Sequence[str] = (
    "DEMO_APP",
    "EXAMPLES",
    "PROJECT_ROOT",
    "TicketForgeTestCase",
    "run_cli",
    "run_cli_capture",
    "snapshot_of",
    "ticket_file",
)


