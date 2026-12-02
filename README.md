# TicketForge

> Ticket → merge, automated. A software factory of agents that turns a GitHub issue into a reviewed, tested, quality-gated pull request — with evidence at every step.

Built for the **Qodo Software Factory Hackathon 2026**.

## What it does

```
ticket → intake → investigate → plan → implement → test → review
       → quality gate → PR → review resolver → approval → merge → monitor
```

Every stage verifies its own output before the pipeline moves on. Nothing merges without evidence.

## Quick start

```bash
python -m ticketforge run examples/demo-ticket.md --target examples/demo-app
python -m ticketforge run examples/demo-ticket.md --target examples/demo-app --dry-run
python -m ticketforge monitor --once --target .
python -m ticketforge gate --review evidence/runs/<run-id>/review.json --tests-pass true --coverage 0.92
```

Requires Python 3.11+. Stdlib only — no runtime dependency for the core pipeline.
`python -m ticketforge.cli` is an alias of `python -m ticketforge` (used by CI).

Exit codes: 0 ok, 2 usage / invalid input, 1 pipeline failure, 3 gate refused.

## Architecture

See [docs/architecture.md](docs/architecture.md) and [docs/pipeline.md](docs/pipeline.md).

## Guided tour (5 min)

New here? Follow [docs/guided-tour.md](docs/guided-tour.md): the idea → the pipeline → the architecture → the rules → the demo → a first run.

## Project layout

```
ticketforge/          # core package
tests/                # unit + integration tests
.github/workflows/    # CI: tests, quality gate, synthetic monitor
docs/                 # architecture, pipeline, verification diagram
evidence/             # machine-readable proof artifacts per run
examples/demo-app/    # demo target app the factory works on
qodo/                 # Qodo review configuration
```

## Status

Pipeline implemented (branch `pipeline`): all 11 CLI commands work end to end
against the demo app — intake, investigate, plan, implement (deterministic
change engine: add-function / add-cli-flag / add-validation), testgen, review,
resolve, gate, pr (via `gh api`), monitor, run. Submission deadline:
2 Dec 2026, midnight PT.

## License

MIT — see [LICENSE](LICENSE).
