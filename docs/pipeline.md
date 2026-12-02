# Pipeline

The TicketForge pipeline turns one GitHub issue into one merged PR. Each stage produces an evidence artifact; the next stage verifies the previous stage's artifact before starting.

## Stages

### 1. Intake — `python -m ticketforge run --ticket N --out <run-dir>` / `intake.py`

- Fetch the issue (title, body, labels, comments).
- Extract: requirements, acceptance criteria, constraints, out-of-scope.
- **Verify**: every acceptance criterion is testable. If not, return `NEEDS-CLARIFICATION`, comment on the issue, and stop. No code is written for an underspecified ticket.
- Artifact: `evidence/runs/<run-id>/ticket.json`.

### 2. Investigate — `investigate.py` (Codebase Wisdom)

- Map the relevant code: files, entry points, callers/callees, existing tests, conventions (style, error handling, naming).
- Record what was read and why; note unknowns explicitly.
- **Verify**: every file the plan will touch is named here, with a one-line reason.
- Artifact: `investigation.md` (investigation notes + file map).

### 3. Plan — `plan.py`

- Concrete plan: ordered steps, files to create/modify, tests to add, risks and rollback.
- **Verify**: plan covers every acceptance criterion from intake; each criterion maps to at least one test.
- Artifact: `plan.md`.

### 4. Implement — `implement.py`

- Apply minimal, focused edits per the plan. One concern per commit.
- **Verify**: `git diff --stat` matches the plan's file list (no surprise files).
- Artifact: `diffstat.txt`.

### 5. Test generation — `testgen.py`

- Add/extend tests for the new behavior; run the full suite.
- **Verify**: new tests fail before the change (or are new files) and pass after; full suite green.
- Artifact: `tests.xml` (JUnit) + test list.

### 6. Review — `review.py`

- Local review pass: style (`ruff`), correctness, security surface, dead code.
- Hand off to Qodo review on the PR.
- **Verify**: every finding has a severity (High/Medium/Low), a file:line, and a concrete fix suggestion.
- Artifact: `review.json`.

### 7. Quality gate — `gate.py`

- Compute the verdict from `review.json` + `tests.xml`:
  - Any valid High or Medium finding open → **FAIL**.
  - Tests failing → **FAIL**.
  - Coverage below 0.80 → **FAIL**.
  - Only Low findings open → **PASS (with reported Lows)**.
- A refused gate exits **3**.
- **Verify**: the verdict is recomputed from evidence, never hand-written; `gate.yml` recomputes it independently in CI.
- Artifact: `gate-verdict.json`.

### 8. PR — `pr.py`

- Open the PR: ticket link, plan summary, evidence links, test results, gate verdict.
- **Verify**: PR body contains all four links (ticket, plan, evidence, gate).
- Artifact: PR number recorded in `run.json`.

### 9. Resolve — `resolve.py` (Review Resolver loop)

- For each open valid High/Medium finding: fix → re-test → re-review → re-gate.
- Repeat until gate PASS or the run is declared `BLOCKED` (with reasons recorded).
- **Verify**: no finding is closed without a fix commit or a written, recorded reason.

### 10. Approve & merge

- Approval label applied only after gate PASS + CI green.
- Squash-merge. One ticket = one PR = one merge.
- **Verify**: merge commit references the ticket; branch deleted after merge.

### 11. Monitor — `monitor.py`

- Synthetic checks on `main` (hourly via `monitor.yml`): CLI smoke tests + demo-app health.
- On failure: open an issue with the failing check and the last green run.
- Artifact: monitor report per run: `monitor-report.json`.

## Failure handling

| Failure | Response |
| --- | --- |
| Underspecified ticket | `NEEDS-CLARIFICATION`, stop, no code |
| Plan doesn't cover a criterion | Plan rejected, re-plan |
| Tests fail | Fix code or test; never delete a test to go green |
| Gate FAIL | Resolver loop; `BLOCKED` if unfixable, never force-merged |
| Flaky test | Quarantine + linked issue, not deletion |
| Monitor alert | Issue opened, pipeline paused for that area until fixed |

## Exit codes

| Code | Meaning |
| --- | --- |
| 0 | OK |
| 1 | Pipeline failure |
| 2 | Usage error |
| 3 | Gate refused |

## Running it

```bash
python -m ticketforge run --ticket 42 --out evidence/runs/<run-id>/      # full pipeline
python -m ticketforge run --ticket 42 --dry-run --out evidence/runs/<run-id>/  # intake + investigate + plan only
python -m ticketforge gate --out evidence/runs/<run-id>/gate-verdict.json       # recompute gate from evidence
python -m ticketforge monitor --once --out evidence/runs/<run-id>/monitor-report.json  # one synthetic check pass
```
