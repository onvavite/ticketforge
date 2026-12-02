"""TicketForge -- a small, dependency-free software factory.

TicketForge moves a ticket through ten stages, from intake to synthetic
monitoring, without ever touching the network and without any third-party
package::

    intake -> investigate -> plan -> implement -> testgen -> review -> gate
           -> pr -> resolve (loop, at most three attempts) -> monitor

Every stage is importable on its own and every stage writes its artifacts into
a working directory, so a run can be inspected, resumed, or replayed.

Submodules are imported lazily (PEP 562) so that ``import ticketforge`` stays
cheap and so that a stage can be imported in isolation, e.g.::

    from ticketforge.gate import evaluate
"""

from __future__ import annotations

import importlib
from typing import Any

__version__ = "0.1.0"

__all__ = [
    "__version__",
    "cli",
    "common",
    "gate",
    "implement",
    "intake",
    "investigate",
    "monitor",
    "plan",
    "pr",
    "resolve",
    "review",
    "run",
    "testgen",
]

#: Mapping of lazy attribute name -> module to import.
_LAZY_MODULES: dict[str, str] = {
    "cli": "ticketforge.cli",
    "common": "ticketforge.common",
    "gate": "ticketforge.gate",
    "implement": "ticketforge.implement",
    "intake": "ticketforge.intake",
    "investigate": "ticketforge.investigate",
    "monitor": "ticketforge.monitor",
    "plan": "ticketforge.plan",
    "pr": "ticketforge.pr",
    "resolve": "ticketforge.resolve",
    "review": "ticketforge.review",
    "run": "ticketforge.run",
    "testgen": "ticketforge.testgen",
}


def __getattr__(name: str) -> Any:
    """Import a submodule the first time it is accessed (PEP 562)."""
    module_name = _LAZY_MODULES.get(name)
    if module_name is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    module = importlib.import_module(module_name)
    globals()[name] = module
    return module


def __dir__() -> list[str]:
    """Return the sorted public names of the package."""
    return sorted(set(__all__) | set(globals()))