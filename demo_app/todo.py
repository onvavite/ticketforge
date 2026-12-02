"""A tiny in-memory task manager (TicketForge demo application).

The module is deliberately small and dependency-free: it is the code base the
TicketForge factory is demonstrated on.  It ships with one intentional bug,
tracked by ``examples/tickets/001-bug-login.json``: ids are stored as integers
but callers very often read them from a command line or an HTTP query string,
so they arrive as strings such as ``"1"``.  The ``==`` comparisons below then
fail silently and the task is never found.
"""

from __future__ import annotations

from typing import Any

Task = dict[str, Any]

_tasks: list[Task] = []
_counter: int = 0


def add(title: str) -> Task:
    """Add a task and return it.

    Args:
        title: Human readable description of the task.

    Returns:
        The freshly created task mapping.
    """
    global _counter
    _counter += 1
    task: Task = {"id": _counter, "title": title, "done": False}
    _tasks.append(task)
    return dict(task)


def list() -> list[Task]:
    """Return every task, in insertion order, as independent copies."""
    return [dict(task) for task in _tasks]


def get(task_id: Any) -> Task | None:
    """Return a copy of the task with the given id, or ``None``."""
    for task in _tasks:
        # FIXME: string ids are silently ignored here (same defect as ticket 001)
        if task["id"] == task_id:
            return dict(task)
    return None


def complete(task_id: Any) -> bool:
    """Mark a task as done and report whether it was found."""
    for task in _tasks:
        # FIXME: string ids are silently ignored here, see ticket 001
        if task["id"] == task_id:
            task["done"] = True
            return True
    return False


def reset() -> None:
    """Forget every task; used by the test suite."""
    global _counter
    _tasks.clear()
    _counter = 0
