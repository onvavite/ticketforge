"""TicketForge CLI — `python -m ticketforge <command>`.

Exit codes: 0 success, 2 usage / invalid input, 1 failure, 3 gate refused.
"""

from __future__ import annotations

import argparse
import sys

from . import __version__
from .common import EXIT_FAIL, EXIT_USAGE, TicketForgeError, UsageError
from .gate import main as gate_main
from .implement import main as implement_main
from .intake import main as intake_main
from .investigate import main as investigate_main
from .monitor import main as monitor_main
from .plan import main as plan_main
from .pr import main as pr_main
from .resolve import main as resolve_main
from .review import main as review_main
from .run import main as run_main
from .testgen import main as testgen_main

COMMANDS = {
    "intake": (intake_main, "parse a ticket Markdown file into ticket.json"),
    "investigate": (investigate_main, "Codebase Wisdom: rank relevant files in the target repo"),
    "plan": (plan_main, "turn a ticket + investigation into plan.md"),
    "implement": (implement_main, "apply the ticket's change to the target repo"),
    "testgen": (testgen_main, "generate tests for the change under tests/"),
    "review": (review_main, "rule-based review -> review.json"),
    "resolve": (resolve_main, "Review Resolver loop (max 3 attempts) -> resolution.md"),
    "gate": (gate_main, "quality gate -> gate-verdict.json (exit 3 when refused)"),
    "pr": (pr_main, "branch + commit + PR via the GitHub API"),
    "monitor": (monitor_main, "synthetic check: dry run + heartbeat -> monitor-report.json"),
    "run": (run_main, "full end-to-end pipeline for one ticket"),
}


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    parser = argparse.ArgumentParser(
        prog="ticketforge",
        description="TicketForge — ticket -> implementation -> tests -> review -> gate -> merge.",
    )
    parser.add_argument("--version", action="version", version=f"ticketforge {__version__}")
    parser.add_argument("command", nargs="?", choices=sorted(COMMANDS),
                        help="pipeline command")
    parsed, rest = parser.parse_known_args(args)
    if not parsed.command:
        parser.print_help()
        return EXIT_USAGE
    try:
        return COMMANDS[parsed.command][0](rest)
    except UsageError as exc:
        print(f"ticketforge: {exc}", file=sys.stderr)
        return EXIT_USAGE
    except TicketForgeError as exc:
        print(f"ticketforge: {exc}", file=sys.stderr)
        return EXIT_FAIL


if __name__ == "__main__":
    raise SystemExit(main())
