# Clean checkout — fresh-install verification

> **Verdict: PASS — the factory installs from a fresh tarball and runs.**
> Package imports, 13 tests + 2 subtests pass, ruff clean, `python -m
> ticketforge --help` works, and a dry-run of the full pipeline completes.
> Everything below is the exact output of a real run. Nothing is estimated.

## How it was verified

| Item | Value |
| --- | --- |
| Date | 2 Dec 2026, 09:37–09:38 PST (17:37–17:38 UTC) |
| Commit checked | `main` @ `88d163f40bda37301408b741f3f9fb0a28e15429` |
| Source | Tarball downloaded via the GitHub API (`gh api repos/onvavite/ticketforge/tarball/88d163f...`), extracted to a fresh directory in `/tmp` — no clone, no prior checkout, no cache |
| Tarball | 279,742 bytes, root `onvavite-ticketforge-88d163f/` |
| Machine | Python 3.12.3 (`/usr/bin/python3`), pytest 9.2.0 and ruff 0.17.6 already installed on this machine — **not** installed by the repo. A bare machine needs `pip install ruff pytest` first, as CI does (`.github/workflows/tests.yml`). |
| Dependencies of the repo | None at runtime — stdlib only. `pyproject.toml` exists (console script `ticketforge`); `pip install .` was not attempted here (externally-managed environment on this machine). |

## Steps and exact results

### 1. Import the package — PASS

```
$ python3 -c "import ticketforge; print(ticketforge.__version__)"
0.1.0
exit_code: 0 | wall: 0.04s
```

### 2. Test suite — PASS

```
$ python3 -m pytest tests/ -q
.............                                                          [100%]
13 passed, 2 subtests passed in 49.20s
exit_code: 0 | wall: 49.70s
```

Note: the suite takes ~49 s (monitor/PR tests include waits and retries) — slow but green.

### 3. Ruff — PASS

```
$ python3 -m ruff check ticketforge tests
All checks passed!
exit_code: 0 | wall: 0.07s
```

### 4. `python -m ticketforge --help` — PASS

```
$ python3 -m ticketforge --help
usage: ticketforge [-h] [--version]
                   [{gate,implement,intake,investigate,monitor,plan,pr,resolve,review,run,testgen}]

TicketForge — ticket -> implementation -> tests -> review -> gate -> merge.
exit_code: 0 | wall: 0.19s
```

### 5. Full pipeline dry-run — PASS

```
$ python3 -m ticketforge run examples/demo-ticket.md --target examples/demo-app --dry-run
run: dry-run complete — report in evidence/runs/TF-001-20261202-173838
exit_code: 0
```

(The report directory was created inside the fresh `/tmp` copy, not in the repo.)

## History

- 2 Dec 2026, 09:22–09:23 PST, `main` @ `275d05e` — verdict **PARTIAL**: the package imported and 2 smoke tests passed, but `python -m ticketforge` failed (`No module named ticketforge.__main__`), the demo app had no code, and there was no `pyproject.toml`. Fixed by the pipeline merge (`c034bd3d`).
- 2 Dec 2026, 09:37–09:38 PST, `main` @ `88d163f` — verdict **PASS** (this file).

## Still not covered by this check

- The full (non-dry-run) end-to-end run on `main` — the finale's phase 2, with a real PR, review, gate verdict and merge.
- Qodo review — the Qodo CLI (2.9.1) is installed but `not_logged_in` (see [evidence/qodo-status.md](../evidence/qodo-status.md)); no Qodo review has run.
- `pip install .` on a bare machine — not attempted (externally-managed environment here).
