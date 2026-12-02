# Clean checkout — fresh-install verification

> **Verdict: PARTIAL — the package imports and its tests pass, but the
> factory cannot run yet.** `python -m ticketforge` fails: the package
> has no `__main__.py`, and there is no packaging (`pyproject.toml`,
> `setup.py`) so nothing is installable. Everything below is the exact
> output of a real run, failures included. Nothing is estimated.

## How it was verified

| Item | Value |
| --- | --- |
| Date | 2 Dec 2026, 09:22–09:23 PST (17:22–17:23 UTC) |
| Commit checked | `main` @ `275d05e593b4afc75fbbb21e276bef48db6b9408` |
| Source | Tarball downloaded via the GitHub API (`gh api repos/onvavite/ticketforge/tarball/main`), extracted to a fresh directory in `/tmp` — no clone, no prior checkout, no cache |
| Tarball | 23,059 bytes, 55 entries, root `onvavite-ticketforge-275d05e/` |
| Machine | Python 3.12.3 (`/usr/bin/python3`), pytest 9.2.0 and ruff 0.17.6 already installed on this machine — **not** installed by the repo. A bare machine needs `pip install ruff pytest` first, as CI does (`.github/workflows/tests.yml`). |
| Dependencies of the repo | None — stdlib only, no `requirements*.txt`, no `pyproject.toml` |

## Steps and exact results

### 1. Import the package — PASS

```
$ python3 -c "import ticketforge; print(ticketforge.__version__)"
0.1.0
exit_code: 0 | wall: 0.07s
```

### 2. `python -m ticketforge --help` — FAIL

```
$ python3 -m ticketforge --help
/usr/bin/python3: No module named ticketforge.__main__; 'ticketforge' is a package and cannot be directly executed
exit_code: 1 | wall: 0.06s
```

Root cause: `ticketforge/` contains no `__main__.py`. The documented
entry point `python -m ticketforge <cmd>` therefore cannot run at all.

### 3. Demo run — FAIL (same cause)

```
$ python3 -m ticketforge run --ticket 42 --out /tmp/ticketforge-clean/evidence-demo-run
/usr/bin/python3: No module named ticketforge.__main__; 'ticketforge' is a package and cannot be directly executed
exit_code: 1 | wall: 0.05s
```

The fresh-ticket demo run (`evidence/ticket-frais.md`: add a `--json`
flag to `list` in `examples/demo-app`) cannot execute either — and the
demo app itself has no code yet (`examples/demo-app/` contains only
`README.md`; there is no `list` command to run).

### 4. Test suite — PASS

```
$ python3 -m pytest tests/ -q
..                                                                       [100%]
2 passed in 0.01s
exit_code: 0 | wall: 0.45s
```

### 5. Lint — PASS

```
$ python3 -m ruff check ticketforge tests
All checks passed!
exit_code: 0 | wall: 0.07s
```

### 6. Extra checks (same directory, same hour)

```
$ python3 -m ticketforge.cli --help
(exit 0, no output — cli.py is a docstring stub; it parses nothing yet)

$ python3 -c "import ticketforge.cli, ticketforge.intake, ticketforge.investigate, \
    ticketforge.plan, ticketforge.implement, ticketforge.testgen, ticketforge.review, \
    ticketforge.gate, ticketforge.pr, ticketforge.resolve, ticketforge.monitor"
all 11 stage modules import OK (exit 0)

$ pip install .
error: externally-managed-environment (exit 1) — this machine's system
Python refuses system-wide installs (PEP 668); a venv would be needed.
Independent of that: the repo has no pyproject.toml / setup.py, so
there is nothing to install in the first place.

$ ls examples/demo-app/
README.md
```

## Summary

| Check | Result |
| --- | --- |
| Package imports, version `0.1.0` | PASS (0.07 s) |
| All 11 stage modules import | PASS |
| `pytest tests/` — 2 passed | PASS (0.45 s wall, 0.01 s tests) |
| `ruff check` | PASS (0.07 s) |
| `python -m ticketforge --help` | **FAIL — no `__main__.py` (exit 1)** |
| `python -m ticketforge run --ticket 42 --out …` | **FAIL — no `__main__.py` (exit 1)** |
| `pip install .` | **FAIL — no packaging files (exit 1)** |
| Demo-ticket run (`--json` flag on `list`) | **BLOCKED — no CLI and no demo-app code yet** |

## What has to change for a green clean checkout

1. Add `ticketforge/__main__.py` so `python -m ticketforge <cmd> --out <path>` runs.
2. Implement `cli.py` (today it is a docstring stub: `--help` prints nothing).
3. Add packaging (`pyproject.toml`) if `pip install ticketforge` is to work.
4. Implement the demo app's `list` command so the fresh ticket in
   `evidence/ticket-frais.md` can actually run end to end.

Total wall time for steps 1–6 above: ~1.1 s of commands (tarball
download ~2 s before that). Re-run this file's steps after any of the
four fixes lands, and update the verdict here — do not edit the outputs
above.
