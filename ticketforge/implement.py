"""`ticketforge implement` — apply the ticket's change to the target repo."""

from __future__ import annotations

import sys
from pathlib import Path

from .changes import apply_change
from .common import TicketForgeError, UsageError, load_ticket, unified_diff_stat


def cmd_implement(ticket_path: str, plan_path: str, target: str) -> dict:
    ticket = load_ticket(ticket_path)
    plan = Path(plan_path)
    if not plan.is_file():
        raise UsageError(f"implement: plan file not found: {plan_path}")
    target_dir = Path(target)
    if not target_dir.is_dir():
        raise UsageError(f"implement: target not found: {target}")
    record = apply_change(ticket, target_dir)
    stat_text, rows = unified_diff_stat(
        {record["file"]: record["before"]}, {record["file"]: record["after"]}
    )
    record["diff_stat"] = stat_text
    record["diff_rows"] = rows
    return record


def main(argv: list[str]) -> int:
    import argparse

    p = argparse.ArgumentParser(prog="ticketforge implement")
    p.add_argument("--ticket", required=True)
    p.add_argument("--plan", required=True)
    p.add_argument("--target", required=True)
    args = p.parse_args(argv)
    try:
        result = cmd_implement(args.ticket, args.plan, args.target)
    except UsageError as exc:
        print(f"implement: {exc}", file=sys.stderr)
        return 2
    except TicketForgeError as exc:
        print(f"implement: {exc}", file=sys.stderr)
        return 1
    print(f"implement: applied {result['change_type']} to {result['file']} (compile OK)")
    print("diff --stat:")
    print(result["diff_stat"])
    return 0
