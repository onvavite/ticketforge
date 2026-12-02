"""CLI entry point (alias): `python -m ticketforge.cli <command> ...`.

This module is the same dispatcher as `python -m ticketforge` (see
``ticketforge/__main__.py``) — both entry points are supported so the
GitHub workflows and the contract CLI agree. It also provides the
``ticketforge`` console-script entry point (``ticketforge.cli:main``).
"""

from __future__ import annotations

import sys

from .__main__ import main as _dispatch


def main(argv: list[str] | None = None) -> int:
    """Run the TicketForge CLI dispatcher."""
    return _dispatch(list(sys.argv[1:] if argv is None else argv))


if __name__ == "__main__":
    raise SystemExit(main())
