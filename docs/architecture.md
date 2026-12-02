# Architecture

## Overview

TicketForge is a small Python CLI (`ticketforge`) plus GitHub Actions glue. One package, one module per pipeline stage, one evidence artifact per run. Stdlib first (Python 3.11+); no runtime dependency is required for the core pipeline.

## Components

```
┌────────────┐     ┌──────────────────────────────────────────────┐
│ GitHub     │     │ TicketForge (CLI, Python stdlib)             │
│ issue (PR) │────▶│ intake → investigate → plan → implement      │
│            │     │        → testgen → review → gate → pr        │
│            │     │        → resolve → monitor                   │
└────────────┘     └──────────────────────────────────────────────┘
        ▲                         │ evidence/runs/<run-id>/
        │ PR + approval label     ▼
        └──────────── merge ◀── quality gate (PASS required)
```

### Core package (`ticketforge/`)

| Module | Responsibility | Input → Output |
| --- | --- | --- |
| `cli.py` | Argument parsing, subcommands, exit codes | argv → stage dispatch |
| `intake.py` | Parse ticket; extract requirements, acceptance criteria, constraints | issue body → `ticket.json` (+ `NEEDS-CLARIFICATION` if underspecified) |
| `investigate.py` | Codebase Wisdom: relevant files, call graph slice, tests, conventions | repo + ticket → `investigation.md` |
| `plan.py` | Concrete implementation plan (files, tests, risks) | investigation → `Plan` |
| `implement.py` | Minimal focused edits per plan | plan → working-tree diff |
| `testgen.py` | Generate/extend tests; run test suite | diff → `tests.xml` |
| `review.py` | Local review (style, correctness, security surface) + Qodo handoff | diff → `review.json` |
| `gate.py` | Quality-gate verdict from evidence | review + tests → `gate-verdict.json` (`PASS`/`FAIL`) |
| `pr.py` | Open/update PR with ticket link, plan, evidence | gate PASS → PR |
| `resolve.py` | Loop over review findings: fix → re-test → re-review | findings → new gate verdict |
| `monitor.py` | Synthetic post-merge checks | merged PR → `monitor-report.json` |

Each module is independently testable and independently runnable from the CLI (`python -m ticketforge <cmd> --out <path>`). Stages communicate through plain dataclasses / JSON files in the run's evidence directory — no shared mutable state, no database.

### Evidence (`evidence/`)

Every run gets `evidence/runs/<run-id>/`:

```
ticket.json  investigation.md  plan.md  diffstat.txt  tests.xml  review.json  gate-verdict.json  run.json
```

`run.json` is the run manifest (ticket, branch, SHAs, stage timings, verdicts). Schemas live in `evidence/schemas/`. Run contents are gitignored; only schemas and the README are committed.

### CI (`.github/workflows/`)

| Workflow | Trigger | Job |
| --- | --- | --- |
| `tests.yml` | push / PR | `ruff` + `pytest` on Python 3.11/3.12 |
| `gate.yml` | PR | Recompute the gate from PR evidence; fail the check on `FAIL` |
| `monitor.yml` | schedule (hourly) + manual | Synthetic checks on `main`; opens an issue on failure |

### Qodo (`qodo/`)

Qodo review configuration for the factory's own PRs: review rules, severity mapping (valid High/Medium block, Low report-only, coverage ≥ 0.80), and the approval-label contract the gate reads. See `qodo/README.md`.

## Design decisions

1. **Stdlib first** — the factory must run anywhere Python runs, with zero install friction and zero cost.
2. **Evidence as the interface** — stages don't call each other in-process; they read/write evidence files. This makes every stage replayable and auditable, and lets CI recompute the gate without re-running the pipeline.
3. **Gate computed, not asserted** — the verdict is derived from `review.json` + `tests.xml`, so a green gate always has a paper trail.
4. **Small modules, one stage each** — a stage can be replaced (e.g. a different reviewer) without touching the rest.
5. **Demo app as first customer** — `examples/demo-app/` is a deliberately small app the factory works on end-to-end before any real repo is onboarded.

## Non-goals

- No hosted service, no database, no paid API in the core path.
- No auto-merge without a human-readable approval label.
- No rewriting of unrelated code (minimal diffs only).

## Security

- Tokens only from environment / GitHub secrets; never logged, never stored in evidence.
- The factory only touches the branch it created for the ticket.
- Review findings that touch secrets, auth, or injection surface are always High severity.
