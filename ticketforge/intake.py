"""`ticketforge intake` — parse a ticket Markdown file into ticket.json."""

from __future__ import annotations

import sys
from pathlib import Path

from .common import UsageError, parse_ticket_file, write_json


def cmd_intake(ticket_path: str, out_dir: str) -> dict:
    ticket = parse_ticket_file(ticket_path)
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    dest = out / "ticket.json"
    write_json(dest, ticket)
    return {"ticket": ticket, "ticket_json": str(dest)}


def main(argv: list[str]) -> int:
    import argparse

    p = argparse.ArgumentParser(prog="ticketforge intake")
    p.add_argument("ticket")
    p.add_argument("--out", required=True)
    args = p.parse_args(argv)
    try:
        result = cmd_intake(args.ticket, args.out)
    except UsageError as exc:
        print(f"intake: {exc}", file=sys.stderr)
        return 2
    print(f"intake: ticket {result['ticket']['id']} — {result['ticket']['title']}")
    print(f"intake: wrote {result['ticket_json']}")
    return 0
