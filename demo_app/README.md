# demo_app

A small task manager written with the Python standard library only. It is the
code base the TicketForge factory is demonstrated on: three example tickets
(`examples/tickets/`) are written against it.

## What it does

`todo.py` keeps tasks in memory and exposes five functions:

| Function | Description |
| --- | --- |
| `add(title)` | Add a task and return it. |
| `list()` | Return every task, in insertion order. |
| `get(task_id)` | Return one task, or `None`. |
| `complete(task_id)` | Mark a task as done; returns `True` when it was found. |
| `reset()` | Forget every task (used by the test suite). |

`__main__.py` wraps them in a command line interface; every command prints JSON.

## The deliberate bug

Ids are stored as integers. `complete()` and `get()` compare the stored id with
the value the caller passes, so an id read from a command line, an environment
variable or a query string arrives as a *string* (`"1"`), never matches the
stored integer (`1`), and the task is silently left untouched.

The defect is tracked by `examples/tickets/001-bug-login.json`; both functions
carry a `FIXME` marker that the repair is expected to remove.

## Files

| File | Purpose |
| --- | --- |
| `todo.py` | The task model and its five functions. |
| `__main__.py` | The command line interface (`python -m demo_app ...`). |
| `README.md` | This document. |
