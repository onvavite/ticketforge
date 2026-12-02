# AGENTS.md — TicketForge factory rules

Rules for every agent (human or automated) working in this repo. These are the factory's operating standards — follow them, don't reinterpret them.

## 1. One principal, one pipeline

The factory runs one pipeline: ticket → intake → investigate → plan → implement → test → review → quality gate → PR → resolve → approve → merge → monitor. No stage is skipped. No stage merges its own output without the next stage's verification.

## 2. Verify before you claim

Never claim a run, a review, or a coverage number is verified without real proof: a command output, a log, a receipt, a test report. An estimate presented as a fact is an invention. If you did not run it, say so.

## 3. Evidence or it didn't happen

Every run writes a machine-readable artifact under `evidence/runs/<run-id>/` (inputs, plan, diff summary, test results, review findings, gate verdict). A stage with no evidence artifact is treated as not done.

## 4. Quality gate is a hard gate

- **Valid High / Medium findings → fix before merge.** No exceptions, no "fix later" tickets.
- **Low findings → reported, not blocking.** Listed in the PR body and in the evidence artifact.
- **Coverage ≥ 0.80 is required.** Below that, the gate refuses.
- The gate verdict is computed from evidence, never hand-written. A refused gate exits **3**.

## 5. Stdlib first

Core package uses Python 3.11+ standard library only. A third-party dependency needs a written justification in the PR (why stdlib can't do it) and a pinned version.

## 6. Small, typed, tested

- Functions do one thing; modules do one stage.
- Public functions carry type hints.
- Every new behavior ships with a test in `tests/` that fails before the change and passes after. No test, no merge.
- Keep the diff minimal: change what the ticket asks, nothing else.

## 7. Style (J2)

- Black-compatible formatting (88 cols), `ruff` clean.
- Docstrings on every public module, class, and function — one line stating what it does, plus inputs/outputs when non-obvious.
- No dead code, no commented-out code, no TODO without a linked issue number.
- Errors are explicit: raise with context, never swallow silently. Exit codes: 0 ok, 2 usage error, 1 pipeline failure, 3 gate refused.

## 8. Secrets

Never put a secret in chat, code, logs, or evidence artifacts. Tokens come from the environment or the CI secret store only. If a secret leaks into a file, stop and report — do not commit it.

## 9. Git discipline

- Work on a feature branch, never directly on `main`.
- One ticket = one branch = one PR. Branch name: `tf-<ticket-number>-<short-slug>`.
- PR body links the ticket, the plan, and the evidence artifact.
- Merge only after: CI green + gate PASS + approval label. Squash-merge.

## 10. Review loop

When Qodo (or the local review stage) raises findings, the Review Resolver addresses them one by one — fix, re-test, re-review — until the gate passes. Do not dismiss a finding without a written reason recorded in the evidence artifact.

## 11. Demo app is the proving ground

`examples/demo-app/` is the factory's first customer. Every pipeline change is exercised end-to-end against it before it touches a real ticket.

## 12. 0 $ rule

No paid service, no paid API, no paid tier is required to run this factory. If a step needs money, that step is out of scope until explicitly approved.
