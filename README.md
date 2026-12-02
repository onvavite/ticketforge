# TicketForge

> **Ticket → merge, automated.** A software factory of agents that turns a GitHub issue into a reviewed, tested, quality-gated pull request — with evidence at every step.

Built for the **Qodo Software Factory Hackathon 2026** (submission deadline: 2 Dec 2026, midnight PT; judging 9 Dec). One ticket, one pipeline, one merge — no stage skipped, no merge without evidence.

![TicketForge pipeline](docs/diagrams/pipeline.svg)

## The story in one paragraph

TicketForge was built across the hackathon's 20 challenges as a guided tour in itself: foundations (days 1–5), the Agentic Toolbox (days 6–10), customization and automation (days 11–20), and a finale that proves the whole thing — a fresh ticket run end to end ([evidence/ticket-frais.md](evidence/ticket-frais.md)) plus a from-scratch install check ([docs/clean-checkout.md](docs/clean-checkout.md)). The factory's own rules are the product: verify before you claim, evidence or it didn't happen, and a hard quality gate before any merge.

## Guided tour — one ticket, ten stops

Each stop produces an evidence artifact; the next stop verifies it before starting. Full detail: [docs/pipeline.md](docs/pipeline.md). The same tour as a flowchart with every verification diamond: [docs/verification-diagram.md](docs/verification-diagram.md).

| # | Stop | What happens | Artifact | The check that must pass |
| --- | --- | --- | --- | --- |
| 1 | **Intake** | Parse the issue: requirements, acceptance criteria, constraints | `ticket.json` | Every criterion testable — else `NEEDS-CLARIFICATION`, stop, no code |
| 2 | **Investigate** | Codebase Wisdom: files, callers, tests, conventions | `investigation.md` | Every file the plan will touch is named, with a reason |
| 3 | **Plan** | Ordered steps, files, tests, risks, rollback | `plan.md` | Every criterion maps to at least one test |
| 4 | **Implement** | Minimal, focused edits — one concern per commit | `diffstat.txt` | `git diff --stat` matches the plan's file list |
| 5 | **TestGen** | Add/extend tests, run the full suite | `tests.xml` | New tests pass; full suite green |
| 6 | **Review** | Local review (style, correctness, security) + Qodo handoff | `review.json` | Every finding has severity + file:line + fix |
| 7 | **Quality gate** | Verdict computed from evidence, never hand-written | `gate-verdict.json` | Valid High/Medium open, tests failing, or coverage < 0.80 → **FAIL** (exit 3) |
| 8 | **PR** | Open the PR: ticket link, plan, evidence, gate verdict | PR number in `run.json` | PR body links ticket, plan, evidence, gate |
| 9 | **Resolve** | Loop over findings: fix → re-test → re-review → re-gate | new verdict | No finding closed without a fix commit or a recorded reason |
| 10 | **Approve + merge** | Squash-merge, one ticket = one PR = one merge | merge commit | CI green + gate PASS + approval label |
| — | **Monitor** | Synthetic checks on `main`, hourly | `monitor-report.json` | On failure: issue opened, area paused |

Between stops 7 and 8 sits the **resolve loop**: a FAIL never proceeds to a PR — it goes back to fixing until the gate passes or the run is declared `BLOCKED` with reasons. Nothing is force-merged.

![TicketForge architecture](docs/diagrams/architecture.svg)

## The contract

The rules every stage obeys ([AGENTS.md](AGENTS.md), [SKILL.md](SKILL.md)):

```bash
python -m ticketforge <cmd> --out <path>   # the only CLI form
```

| Exit code | Meaning |
| --- | --- |
| 0 | OK |
| 1 | Pipeline failure |
| 2 | Usage error |
| 3 | Gate refused |

**Gate:** valid High/Medium findings block; Low findings are reported, not blocking; coverage ≥ 0.80 is required. **Evidence:** every run writes `evidence/runs/<run-id>/` (`ticket.json`, `investigation.md`, `plan.md`, `diffstat.txt`, `tests.xml`, `review.json`, `gate-verdict.json`, `monitor-report.json`, `run.json`). No evidence = stage not done. **Cost:** 0 $ — stdlib only, Python 3.11+. **Secrets:** never in chat, code, logs, or evidence.

## Try it in 5 minutes

From a fresh checkout (no install step — there is no packaging yet, see [limits](#honest-limits)):

```bash
git clone https://github.com/onvavite/ticketforge.git
cd ticketforge
python3 -c "import ticketforge; print(ticketforge.__version__)"  # 0.1.0
python3 -m pytest tests/ -q                                      # 2 passed
python3 -m ruff check ticketforge tests                           # All checks passed!
```

Then read the tour in order: [docs/guided-tour.md](docs/guided-tour.md) → [docs/pipeline.md](docs/pipeline.md) → [docs/architecture.md](docs/architecture.md) → [docs/verification-diagram.md](docs/verification-diagram.md) → [AGENTS.md](AGENTS.md).

> **What you cannot try yet:** `python -m ticketforge --help` fails today — the package has no `__main__.py` and `cli.py` is still a stub (see [docs/clean-checkout.md](docs/clean-checkout.md) for the exact error). The full `run` on the fresh ticket is the finale's next step, not a finished feature.

## Evidence & proofs

Everything claimed here links to a real artifact. If a link has no proof behind it, the claim is not made.

| Claim | Proof |
| --- | --- |
| Tests pass on `main` | CI `tests` workflow: [run 46933061991 on `275d05e`](https://github.com/onvavite/ticketforge/actions/runs/46933061991) — completed, success (14 `tests` runs so far, all success; `gate` and `monitor` workflows have not run yet — no PRs, no hourly tick yet) |
| Clean checkout from a fresh tarball | [docs/clean-checkout.md](docs/clean-checkout.md) — exact outputs, including the two failures |
| Qodo CLI status, verified | [evidence/qodo-status.md](evidence/qodo-status.md) — CLI 2.9.1, `not_logged_in`, 0 skills installed, verbatim outputs in `evidence/qodo-*-verbatim.*` |
| How Qodo will be used | [qodo/qodo-usage.md](qodo/qodo-usage.md) — planned integration, real commands only (`review`, `plan-review`; no `gen`, no `cover` — they don't exist) |
| Gate verdict format | [evidence/gate-verdict.json](evidence/gate-verdict.json) — template, `status: template_not_run` (no real verdict yet) |
| Fresh ticket for the finale | [evidence/ticket-frais.md](evidence/ticket-frais.md) — add a `--json` flag to `list` in `examples/demo-app` |
| Run log | [evidence/run-log.md](evidence/run-log.md) — every step timestamped, with its proof |
| Diagrams | [docs/diagrams/](docs/diagrams/) — Mermaid sources + renders, regenerated with `render.py` |

## Honest limits

- **The CLI does not run yet.** All 11 stage modules are docstring stubs; `python -m ticketforge --help` exits 1 (`No module named ticketforge.__main__`). The next implementation step is `__main__.py` + `cli.py` — tracked in [docs/clean-checkout.md](docs/clean-checkout.md).
- **No Qodo review has run.** The Qodo CLI (2.9.1) is installed but `not_logged_in` (empty `auth.key`, no login process alive, no skills, no tool catalog). Until the login completes, the gate's Qodo check stays `not_run_login_blocked` — documented, not faked. See [evidence/qodo-status.md](evidence/qodo-status.md).
- **The demo app has no code yet** (`examples/demo-app/` is a README only), so the fresh ticket cannot run end to end today.
- **No packaging**: no `pyproject.toml`, so `pip install ticketforge` does not work (the skeleton README's "packaging in progress" note was accurate).
- **No coverage measurement is wired yet** — the ≥ 0.80 gate rule is specified in [docs/pipeline.md](docs/pipeline.md) but has no tool behind it until the test stage lands.

## Project layout

```text
ticketforge/          # core package — one module per stage (stdlib only)
tests/                # unit + integration tests (pytest)
.github/workflows/    # CI: tests.yml, gate.yml (recompute gate on PR), monitor.yml (hourly)
docs/                 # architecture.md, pipeline.md, verification-diagram.md,
                      # guided-tour.md, clean-checkout.md, diagrams/
evidence/             # proof artifacts per run (runs/ is gitignored; schemas committed)
examples/demo-app/    # demo target app — the factory's first customer
qodo/                 # Qodo review configuration + usage docs
```

## License

MIT — see [LICENSE](LICENSE).
