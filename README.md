# TicketForge

![TicketForge — Ticket to merge, automated.](docs/diagrams/hero.svg)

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

From a fresh checkout:

```bash
git clone https://github.com/onvavite/ticketforge.git
cd ticketforge
python3 -c "import ticketforge; print(ticketforge.__version__)"  # 0.1.0
python3 -m pytest tests/ -q
python3 -m ruff check ticketforge tests
python3 -m ticketforge --help
python3 -m ticketforge run examples/demo-ticket.md --target examples/demo-app --dry-run
```

Then read the tour in order: [docs/guided-tour.md](docs/guided-tour.md) → [docs/pipeline.md](docs/pipeline.md) → [docs/architecture.md](docs/architecture.md) → [docs/verification-diagram.md](docs/verification-diagram.md) → [AGENTS.md](AGENTS.md).

## Evidence & proofs

Everything claimed here links to a real artifact. If a link has no proof behind it, the claim is not made.

| Claim | Proof |
| --- | --- |
| Tests pass on `main` | CI `tests` workflow ([runs](https://github.com/onvavite/ticketforge/actions/workflows/tests.yml)) — latest verified run [46933210092 on `c034bd3`](https://github.com/onvavite/ticketforge/actions/runs/46933210092), completed, success |
| Clean checkout from a fresh tarball | [docs/clean-checkout.md](docs/clean-checkout.md) — exact outputs, re-verified on the merged main |
| Qodo CLI status, verified | [evidence/qodo-status.md](evidence/qodo-status.md) — CLI 2.9.1, `not_logged_in`, 0 skills installed, verbatim outputs in `evidence/qodo-*-verbatim.*` |
| How Qodo will be used | [qodo/qodo-usage.md](qodo/qodo-usage.md) — planned integration, real commands only (`review`, `plan-review`; no `gen`, no `cover` — they don't exist) |
| Gate verdict format | [evidence/gate-verdict.json](evidence/gate-verdict.json) — template, `status: template_not_run` (no real verdict yet) |
| Fresh ticket for the finale | [evidence/ticket-frais.md](evidence/ticket-frais.md) — add a `--json` flag to `list` in `examples/demo-app` |
| Run log | [evidence/run-log.md](evidence/run-log.md) — every step timestamped, with its proof |
| Diagrams | [docs/diagrams/](docs/diagrams/) — Mermaid sources + renders (SVG + JPG), regenerated with `render.py`; hero banner `hero.svg` |

## Honest limits

- **No Qodo review has run.** The Qodo CLI (2.9.1) is installed but `not_logged_in` — the sign-in completes but the CLI cannot save credentials on this machine (no OS keychain; `--local-auth-storage` not authorized). Until the login completes, the gate's Qodo check stays `not_run_login_blocked` — documented, not faked. See [evidence/qodo-status.md](evidence/qodo-status.md).
- **The fresh-ticket end-to-end run on `main` has not happened yet.** The pipeline was verified ticket by ticket (TF-001/002/003, gate PASS, coverages 0.93–0.97) and on a throwaway repo PR; the finale run on the merged `main` is the next step.
- **The `run.json` schema wants an integer ticket number** while Markdown tickets use string ids (`TF-001`) — the manifest writes both `ticket` (string) and `ticket_number` (integer or null).
- **Branch protection requires green checks** (`tests` on 3.11/3.12, `factory quality gate`) — merges of work-in-progress branches need an admin bypass until the checks are green.

## Project layout

```text
ticketforge/          # core package — one module per stage (stdlib only)
tests/                # unit + integration tests (pytest)
.github/workflows/    # CI: tests.yml, gate.yml (recompute gate on PR), monitor.yml (hourly)
docs/                 # architecture.md, pipeline.md, verification-diagram.md,
                      # guided-tour.md, clean-checkout.md, diagrams/ (hero.svg,
                      # architecture.svg/.jpg, pipeline.svg/.jpg, .mmd sources)
evidence/             # proof artifacts per run (runs/ is gitignored; schemas committed)
examples/demo-app/    # demo target app — the factory's first customer
qodo/                 # Qodo review configuration + usage docs
pyproject.toml        # packaging (console script `ticketforge`)
scripts/              # API-only push helpers (no local git push)
```

## License

MIT — see [LICENSE](LICENSE).
