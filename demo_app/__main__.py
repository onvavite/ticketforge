"""Command line interface of the demo task manager.

Run it from the project root::

    python -m demo_app add "write the release notes"
    python -m demo_app list
    python -m demo_app complete 1
    python -m demo_app export out.json

Every command prints JSON on stdout, which keeps the output easy to consume
from a shell pipeline.
"""

from __future__ import annotations

import argparse
import json
import sys
from typing import Any, Sequence

try:  # ``python -m demo_app`` from the project root
    from . import todo
except ImportError:  # direct script execution inside demo_app/
    import todo  # type: ignore[no-redef]


def _print(payload: Any) -> None:
    """Write a JSON document to stdout."""
    print(json.dumps(payload, indent=2, ensure_ascii=False))


def build_parser() -> argparse.ArgumentParser:
    """Build the demo application argument parser."""
    parser = argparse.ArgumentParser(
        prog="demo_app",
        description="A minimal in-memory task manager (TicketForge demo).",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    add_parser = sub.add_parser("add", help="add a task and print it")
    add_parser.add_argument("title", help="title of the new task")

    sub.add_parser("list", help="list every task")

    complete_parser = sub.add_parser("complete", help="mark a task as done")
    complete_parser.add_argument("task_id", help="id of the task, integer or string")

    get_parser = sub.add_parser("get", help="print a single task")
    get_parser.add_argument("task_id", help="id of the task, integer or string")

    export_parser = sub.add_parser("export", help="write every task to a JSON file")
    export_parser.add_argument("path", nargs="?", default="-", help="destination file, '-' for stdout")

    sub.add_parser("reset", help="forget every task")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Run the demo command line and return a process exit code."""
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.command == "reset":
        todo.reset()
        _print({"reset": True})
        return 0

    if args.command == "add":
        _print(todo.add(args.title))
        return 0
    if args.command == "list":
        _print(todo.list())
        return 0
    if args.command == "complete":
        _print({"found": todo.complete(args.task_id)})
        return 0
    if args.command == "get":
        _print(todo.get(args.task_id))
        return 0
    if args.command == "export":
        try:
            from .export import export_to_json  # type: ignore[import-not-found]
        except ImportError:
            try:
                from export import export_to_json  # type: ignore[no-redef]
            except ImportError:
                _print({"error": "export helper is not installed yet (see ticket 002)"})
                return 1
        text = export_to_json(None if args.path == "-" else args.path)
        if args.path == "-":
            sys.stdout.write(text + "\n")
        else:
            _print({"written": args.path, "bytes": len(text)})
        return 0
    parser.error(f"unknown command {args.command!r}")
    return 2


if __name__ == "__main__":  # pragma: no cover - manual entry point
    raise SystemExit(main())
