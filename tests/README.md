# TicketForge — Tests & CI

Test suite and CI workflows for the TicketForge software factory
(Qodo Software Factory Hackathon 2026).

## Decisions (2 Dec 2026, tests-ci specialist)

- **Runner: pytest, framework: stdlib unittest.** pytest discovers the
  `unittest.TestCase` classes natively, so the suite stays stdlib-only
  while CI uses the runner the architect's `tests.yml` already had.
  `ruff check` runs first (AGENTS.md rule 7).
- **Python 3.11 / 3.12** (architecture doc: Python 3.11+).
- **Coverage floor 80%**, enforced in CI (`coverage report --fail-under=80`).

## Run locally

```bash
python -m pytest tests/ -q            # via pytest (as CI does)
python -m unittest discover -s tests -v  # or plain stdlib
ruff check ticketforge tests
python -m coverage run -m pytest tests/ -q
python -m coverage report -m
```

## Layout

- `tests/test_intake.py` — `intake` (nominal + invalid ticket)
- `tests/test_investigate.py` — `investigate`
- `tests/test_plan.py` — `plan`
- `tests/test_implement.py` — `implement` (real diff) + `testgen`
- `tests/test_review.py` — `review` + `review.json` schema
- `tests/test_gate.py` — `gate` (pass / refuse exit 3 / invalid input)
  + `gate --run` mode
- `tests/test_resolve.py` — `resolve` (max 3 attempts)
- `tests/test_monitor.py` — `monitor` + `pr` contract
- `tests/test_cli.py` — CLI surface (`--help`, exit codes) + full `run`

Fixtures mirror the real change engine: tickets carry YAML
front-matter (`id`, `title`, `change_type`, `target_file`,
`acceptance_criteria`) and targets are flat modules with a covering
test-suite, so a full `run` can genuinely pass its gate.

## CI

- `.github/workflows/tests.yml` — ruff + pytest on Python 3.11/3.12
  + coverage report, floor 80%.
- `.github/workflows/gate.yml` — factory review + gate on every PR
  (demo app; tests_pass / coverage measured, not asserted); the PR
  fails if the gate refuses.
- `.github/workflows/monitor.yml` — hourly synthetic monitor check (J20)
  on the demo app.

## Exit-code contract under test (verified in `ticketforge/common.py`)

| Exit | Meaning |
|------|---------|
| 0 | success |
| 1 | failure |
| 2 | usage / invalid input |
| 3 | gate refused |

## Divergences with the scaffold docs — RÉSOLUES (phase 2)

The implementation follows the coordinator brief, not the docs'
variants: exit codes 2 = usage / 1 = failure (`common.py`),
artifacts `ticket.json` / `investigation.md` / `gate-verdict.json` /
`monitor-report.json`, entry `python -m ticketforge <cmd>`.
`--out` is a FILE path for investigate / plan / review / gate /
resolve / monitor, a DIRECTORY for intake / run.

## Quirks of the implementation, tested as-is

- `intake` on a missing ticket file crashes with a `FileNotFoundError`
  traceback and exits 1 (not usage error 2).
- `monitor` on a missing target exits 1 (not 2).
- `gate` is lenient: a review without a `findings` key passes, and
  coverage above 1.0 passes (no upper-bound check).
- `plan` on an empty investigation still succeeds (target `TBD`
  when the ticket has no `target_file`).
- `resolve` trusts the re-review: a finding absent from the code is
  silently cleared (exit 0). A failed fix attempt stops the loop
  after 1 attempt, not 3. `resolve` on a review without a `summary`
  block and no open findings crashes with `KeyError: 'summary'`
  (exit 1) — fixtures therefore always include the summary the real
  reviewer emits.
- `resolve`'s secret fix inserts `import os` before the module
  docstring.
- Network paths (`pr` creation, `gate --pr` success, `run --ticket N`
  issue fetch) cannot be covered offline; their failure paths are
  tested against a fake remote instead.

## How coverage is measured (subprocess problem)

The tests invoke the CLI in subprocesses, so a plain
`coverage run -m pytest` measures ~19% (only imports). With
`TICKETFORGE_COVERAGE=1`, the helper runs the identical command
under `coverage run --parallel-mode --source=ticketforge`
(same argv, same exit codes) and `coverage combine` merges the
data files. Measured locally 2 Dec 2026 against main `c034bd3`:
**85%** (1348 statements, 203 missed) — above the 80% floor.
Remaining gaps are mostly network paths (`pr` creation,
`gate --pr` success, `run --ticket N` issue fetch) that cannot
be covered offline, plus dead defensive code and the
`measure_coverage` missed-lines parsing (see the known bug
below).
