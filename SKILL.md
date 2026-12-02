# TicketForge Factory Skill (SKILL.md)

## Name

ticketforge — ticket-to-merge software factory

## When to use

Use this skill when the user asks to turn a GitHub issue (ticket) into a merged pull request through the TicketForge pipeline, or to run, inspect, or extend any stage of that pipeline.

## What the factory does

TicketForge automates the full ticket lifecycle:

1. **Intake** (`ticketforge/intake.py`) — parse the ticket, extract requirements, acceptance criteria, and constraints; reject underspecified tickets with a clarification request.
2. **Investigate** (`ticketforge/investigate.py`) — Codebase Wisdom: map the relevant code, dependencies, tests, and conventions before writing anything.
3. **Plan** (`ticketforge/plan.py`) — produce a concrete implementation plan (files to touch, tests to add, risks) and verify it against the investigation.
4. **Implement** (`ticketforge/implement.py`) — apply the change in minimal, focused edits.
5. **Test generation** (`ticketforge/testgen.py`) — generate/extend tests for the new behavior; run them.
6. **Review** (`ticketforge/review.py`) — local review pass (style, correctness, security surface), then Qodo review on the PR.
7. **Quality gate** (`ticketforge/gate.py`) — verdict from evidence: High/Medium findings block, Low findings are reported.
8. **PR** (`ticketforge/pr.py`) — open the pull request with ticket link, plan, and evidence.
9. **Resolve** (`ticketforge/resolve.py`) — loop over review findings until the gate passes.
10. **Monitor** (`ticketforge/monitor.py`) — synthetic checks after merge; alert on regression.

## How to run

```bash
python -m ticketforge run --ticket 42 --out evidence/runs/<run-id>/   # full pipeline on issue #42
python -m ticketforge run --ticket 42 --dry-run --out evidence/runs/<run-id>/  # plan only, no writes
python -m ticketforge gate --out evidence/runs/<run-id>/gate-verdict.json      # re-evaluate the quality gate
python -m ticketforge monitor --once --out evidence/runs/<run-id>/monitor-report.json  # one synthetic check pass
```

## Rules (binding)

- **Verify before you claim**: no run, review, or coverage is "verified" without a real artifact (log, test report, receipt). See `AGENTS.md` rule 2.
- **Evidence or it didn't happen**: every run writes `evidence/runs/<run-id>/`. No evidence = stage not done.
- **Gate is hard**: valid High/Medium findings block merge; Low findings are reported, not blocking; coverage ≥ 0.80 is required; a refused gate exits 3.
- **Stdlib first**: core package is Python 3.11+ stdlib only; any new dependency needs written justification.
- **0 $**: no paid service is required to run the factory.
- **Secrets**: never in chat, code, logs, or evidence. Environment / CI secrets only.

## Outputs

- A pull request linked to the ticket, with plan + evidence.
- `evidence/runs/<run-id>/` artifacts: `ticket.json`, `investigation.md`, `plan.md`, `diffstat.txt`, `tests.xml`, `review.json`, `gate-verdict.json`, `monitor-report.json`, `run.json`.
- Gate verdict: `PASS` or `FAIL` with the blocking findings listed; a refused gate exits 3.

## Repo map

| Path | Purpose |
| --- | --- |
| `ticketforge/` | Core package, one module per stage |
| `tests/` | Unit + integration tests |
| `.github/workflows/` | `tests.yml`, `gate.yml`, `monitor.yml` |
| `docs/` | `architecture.md`, `pipeline.md`, `verification-diagram.md`, `guided-tour.md` |
| `evidence/` | Run artifacts (gitignored `runs/` content, schemas kept) |
| `examples/demo-app/` | Demo target app |
| `qodo/` | Qodo review configuration |

## Failure modes

- Underspecified ticket → intake returns `NEEDS-CLARIFICATION`, pipeline stops, no code written.
- Gate FAIL → resolver loop runs; if findings can't be fixed, the run is marked `BLOCKED` with reasons, never force-merged.
- Flaky test → quarantine with a linked issue; never delete a test to make CI green.
