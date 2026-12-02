"""Ledger — a tiny demo CLI for TicketForge (add / list / total).

Entries are stored as JSON in the file pointed to by LEDGER_FILE
(default: ledger.json next to this script).
"""

import argparse
import json
import os
from pathlib import Path

DEFAULT_FILE = Path(__file__).resolve().parent / "ledger.json"


def ledger_path() -> Path:
    return Path(os.environ.get("LEDGER_FILE", str(DEFAULT_FILE)))


def load_entries() -> list[dict]:
    path = ledger_path()
    if not path.is_file():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return []
    return data if isinstance(data, list) else []


def save_entries(entries: list[dict]) -> None:
    ledger_path().write_text(json.dumps(entries, indent=2) + "\n", encoding="utf-8")


def cmd_add(amount: float, label: str) -> int:
    entries = load_entries()
    entries.append({"amount": amount, "label": label})
    save_entries(entries)
    print(f"added: {label} {amount:.2f}")
    return 0


def cmd_list() -> int:
    entries = load_entries()
    if not entries:
        print("no entries")
        return 0
    for entry in entries:
        print(f"{entry['label']}: {entry['amount']:.2f}")
    return 0


def cmd_total() -> int:
    total = sum(entry["amount"] for entry in load_entries())
    print(f"total: {total:.2f}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="ledger", description="Tiny ledger CLI.")
    subparsers = parser.add_subparsers(dest="command", required=True)
    add_parser = subparsers.add_parser("add", help="Add an entry.")
    add_parser.add_argument("--amount", type=float, required=True)
    add_parser.add_argument("--label", required=True)
    list_parser = subparsers.add_parser("list", help="List entries.")  # noqa: F841 — name is the TicketForge add-cli-flag anchor
    total_parser = subparsers.add_parser("total", help="Show the total.")  # noqa: F841
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.command == "add":
        return cmd_add(args.amount, args.label)
    if args.command == "list":
        return cmd_list()
    if args.command == "total":
        return cmd_total()
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
