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
pip install ticketforge          # (packaging in progress)
ticketforge run --ticket 42      # run the full factory on issue #42
ticketforge run --ticket 42 --dry-run
```

Requires Python 3.11+. Stdlib first — no heavy dependencies for the core pipeline.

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

Scaffold in progress — see the `scaffold` branch. Submission deadline: 2 Dec 2026, midnight PT.

## License

MIT — see [LICENSE](LICENSE).
