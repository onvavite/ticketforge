"""Entry point for ``python -m ticketforge``.

See :mod:`ticketforge.cli` for the command line surface::

    python -m ticketforge run --ticket examples/tickets/001-bug-login.json \\
        --repo demo_app --workdir .ticketforge-demo
"""

from __future__ import annotations

import sys

from ticketforge.cli import main

if __name__ == "__main__":
    sys.exit(main())