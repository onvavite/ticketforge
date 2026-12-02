# TicketForge

![TicketForge — ticket to merge-ready pull request. Pure Python standard library, no third-party dependency, no network call.](docs/diagrams/hero.svg)

> **Ticket → merge-ready pull request.** A software factory in ten stages that carries a single ticket from intake to a merge-ready pull request description, with **no third-party dependency and no network call**. Every stage writes its artifacts into one working directory, so a run is reproducible, inspectable and testable.

![TicketForge pipeline — the ten stages](docs/diagrams/pipeline.svg)

## The arc: ten stages

Each stage writes its artifacts into the working directory (`--workdir`, default `.ticketforge`); the next stage reads them. Stage order, artifact names and the gate rule below are taken from the code (`ticketforge/run.py`, `ticketforge/gate.py`, `ticketforge/monitor.py`).

| # | Stage | Module | What happens | Artifacts |
| --- | --- | --- | --- | --- |
| 1 | **Intake** | `intake.py` | Parse a ticket (JSON file or Markdown text), normalise and validate it | `ticket.json` |
| 2 | **Investigate** (*Codebase Wisdom*) | `investigate.py` | Index the `*.py` files of the repository with `ast`, extract its definitions, search it with the ticket words | `investigation.json` / `investigation.md` |
| 3 | **Plan** | `plan.py` | Build a numbered plan whose steps each carry `files`, a description and acceptance criteria | `plan.json` / `plan.md` |
| 4 | **Implement** | `implement.py` | Snapshot the repository into `<workdir>/repo` (the original is never modified) and apply the declarative patches of the plan | `changes.json` |
| 5 | **Testgen** | `testgen.py` | Generate one `unittest` file per touched module, named after the acceptance criteria, then run them | `tests/test_*.py`, `test_results.json` |
| 6 | **Review** | `review.py` | Run a deterministic local review (compile check, long lines, `TODO` markers, bare `except:`, trailing whitespace, tab indentation, missing final newline, unused imports, oversized files) and render the **Qodo handoff** an external reviewer starts from | `review.json`, `review.md`, `qodo_handoff.md` |
| 7 | **Quality gate** | `gate.py` | Compute the verdict, never write it by hand: `PASS` only with no error finding, no failing or erroring test and a score `>= 80` | `gate.json` / `gate.md` |
| 8 | **Pull request** | `pr.py` | Build the PR description (title, summary, plan, changes, tests, gate verdict, review findings, checklist). No GitHub call, no network | `pr.md` |
| 9 | **Resolve** | `resolve.py` | Only when the gate refused: fix, re-test, re-review, re-gate, at most **3 attempts**; skipped when the gate passes on the first attempt | `resolve.json` |
| 10 | **Monitor** | `monitor.py` | Synthetic checks (artifacts present, package imports, `--help` answers, sandbox compiles, generated tests pass, gate verdict, journal written) | `monitor.json` / `monitor.md` |

A full run also writes `pipeline_report.json` / `pipeline_report.md` and appends one JSON line per stage to `journal.jsonl`.

![TicketForge architecture](docs/diagrams/architecture.svg)

## The contract

```bash
python -m ticketforge <command> [--workdir DIR] [--json]
```

Global options — `--workdir DIR` (the artifact directory, default `.ticketforge`) and
`--json` (a machine-readable summary instead of plain text) — are accepted before
or after the sub-command.

Eleven sub-commands: `intake`, `investigate`, `plan`, `implement`, `testgen`,
`review`, `gate`, `pr`, `resolve`, `monitor`, `run`. Every one answers `--help`.

| Sub-command | Specific options |
| --- | --- |
| `intake` | `--ticket SOURCE` (required) — ticket file path or inline ticket text |
| `investigate`, `plan` | `--ticket SOURCE` (optional), `--repo DIR` (default `<workdir>/repo`) |
| `implement`, `review`, `gate`, `pr` | — |
| `testgen` | `--no-run` (generate only), `--timeout SECONDS` (default 120) |
| `resolve` | `--max-attempts N` (default 3, hard-capped at 3) |
| `monitor` | — |
| `run` | `--ticket SOURCE` (required), `--repo DIR` (default `demo_app`), `--max-attempts N`, `--timeout SECONDS` |

### Exit codes

| Code | Constant | Meaning |
| --- | --- | --- |
| `0` | `EXIT_OK` | every stage ran and the quality gate passed |
| `1` | `EXIT_ERROR` | a stage failed, or the monitoring found a broken delivery |
| `2` | `EXIT_USAGE` | usage error: unknown command, missing required option |
| `3` | `EXIT_GATE_REFUSED` | the gate still refuses the change after the resolve loop |

### The quality gate

`ticketforge/gate.py` computes the verdict; nothing can tell it "PASS". Three
checks are blocking:

1. `no_error_findings` — no error finding in the local review (an error finding means the code does not compile);
2. `tests_passing` — no failing or erroring test in the generated suite;
3. `score_threshold` — score `>= 80`, where the score is `100 − 10×error − 5×warning − 1×info − 40×failed_test_ratio`, clamped to 0..100.

`plan_changes_applied`, `acceptance_criteria_documented` and `review_scope` are
reported but **not** blocking.

## Try it

No install step and no dependency — the whole package is Python standard library.

```bash
# from the repository root
python3 -m ticketforge --help                 # the CLI, no install step
python3 -m ticketforge --version              # 0.1.0

# the whole arc in one command: intake -> ... -> monitor
python3 -m ticketforge run --ticket examples/tickets/001-bug-login.json --repo demo_app --workdir /tmp/tf-demo

# one stage at a time, on the same working directory
python3 -m ticketforge intake     --ticket examples/tickets/001-bug-login.json --workdir /tmp/tf-demo
python3 -m ticketforge investigate --repo demo_app --workdir /tmp/tf-demo
python3 -m ticketforge plan        --workdir /tmp/tf-demo
python3 -m ticketforge implement   --workdir /tmp/tf-demo
python3 -m ticketforge testgen     --workdir /tmp/tf-demo
python3 -m ticketforge review      --workdir /tmp/tf-demo
python3 -m ticketforge gate        --workdir /tmp/tf-demo
python3 -m ticketforge pr          --workdir /tmp/tf-demo
python3 -m ticketforge resolve     --max-attempts 3 --workdir /tmp/tf-demo
python3 -m ticketforge monitor     --workdir /tmp/tf-demo

# machine-readable stage summaries, and the artifacts left behind
python3 -m ticketforge gate --workdir /tmp/tf-demo --json
ls /tmp/tf-demo        # ticket.json ... pipeline_report.json, journal.jsonl
```

Then the test suite:

```bash
python3 -m unittest discover -s tests        # standard library only
python3 -m unittest discover -s tests -v     # verbose
python3 -m unittest discover -s tests tests.test_run tests.test_cli
```

`tests/test_cli.py` drives the CLI through `subprocess` (`python -m ticketforge ...`) on
disposable `tempfile` working directories, so no test writes inside the repository.

Optional, for a real install:

```bash
pip install .        # provides the console script `ticketforge`
```

## Repository layout

```text
ticketforge-claude/
├── ticketforge/            the package (one module per stage)
│   ├── __main__.py         python -m ticketforge entry point
│   ├── cli.py              argparse interface, eleven sub-commands, exit codes
│   ├── common.py           Ticket, journal, JSON helpers, exit code constants
│   ├── intake.py           stage 1  -- ticket parsing and validation
│   ├── investigate.py      stage 2  -- Codebase Wisdom index and search
│   ├── plan.py             stage 3  -- numbered plan with acceptance criteria
│   ├── implement.py        stage 4  -- snapshot and declarative patches
│   ├── testgen.py          stage 5  -- unittest generation and execution
│   ├── review.py           stage 6  -- local review + Qodo handoff
│   ├── gate.py             stage 7  -- computed quality gate
│   ├── pr.py               stage 8  -- pull request description (no network)
│   ├── resolve.py          stage 9  -- fix / re-test / re-review loop
│   ├── monitor.py          stage 10 -- synthetic delivery checks
│   └── run.py              the orchestrator that chains the ten stages
├── docs/diagrams/          Mermaid sources, renders and the hero banner
├── tests/                  the unittest suite (stdlib only)
├── examples/tickets/       001-bug-login.json, 002-feature-export.json, 003-docs-readme.json
├── demo_app/               the demo repository the factory is demonstrated on
├── .github/workflows/      tests.yml, gate.yml, monitor.yml
└── pyproject.toml
```

## Continuous integration

* **`tests.yml`** — on every push and pull request, compile the package and the tests and run the suite on Python 3.10, 3.11 and 3.12.
* **`gate.yml`** — on every pull request, run the suite then a complete pipeline run on `examples/tickets/001-bug-login.json`; the job fails when the exit code is `3` (gate refused) or `1` (error).
* **`monitor.yml`** — every day at 09:00 UTC, or on demand, run the synthetic monitoring on a working directory.

## Evidence and proofs

Everything claimed here points at a real link. The numbers below are **as reported
by the build report of 2 Dec 2026** and are not re-verified from this checkout —
the CI runs are the proof.

| Claim | Proof |
| --- | --- |
| The suite runs in CI on Python 3.10 / 3.11 / 3.12 | [`tests.yml`](https://github.com/onvavite/ticketforge/actions/workflows/tests.yml?query=branch%3Aarchive%2Fpiste-b-claude), filtered on branch `archive/piste-b-claude` |
| The whole pipeline runs end to end in CI, and the gate is enforced there | [`gate.yml`](https://github.com/onvavite/ticketforge/actions/workflows/gate.yml) — suite plus a full run on `examples/tickets/001-bug-login.json`, failing on exit 1 or 3 |
| Synthetic monitoring runs daily | [`monitor.yml`](https://github.com/onvavite/ticketforge/actions/workflows/monitor.yml) |
| First CI run on this branch succeeded | Branch [`archive/piste-b-claude`](https://github.com/onvavite/ticketforge/tree/archive/piste-b-claude), first CI run 2 Dec 2026 — a new run appears after the push that carries these docs |
| The diagrams come from Mermaid sources, not hand-drawn images | [docs/diagrams/](docs/diagrams/) — `.mmd` sources, SVG and JPEG renders, `render.py` (public mermaid.ink renderer, no key, no cost) |
| 333 tests, 0 failures, about 21 s, 89 % coverage | Build report of 2 Dec 2026 — **as reported, not re-verified here**; CI is the proof |

## Honest limits

* **No Qodo review has run on this repository.** Stage 6 writes the handoff an external reviewer starts from (`qodo_handoff.md`); nothing has consumed it yet. The diagrams and this README say so instead of implying a review happened.
* **The test numbers are reported, not re-verified.** 333 tests, 0 failures, about 21 s and 89 % coverage come from the build report of 2 Dec 2026. This repository carries no coverage configuration (`pyproject.toml` has no `[tool.coverage]` section), so the coverage figure cannot be reproduced here without adding one — the CI run is the proof.
* **Stage 8 produces a description, not a pull request.** No GitHub call is ever made: "merge-ready pull request description" means `pr.md`, and opening the PR stays a human step.
* **The resolve loop auto-fixes only three cosmetic rules** — `trailing_whitespace`, `missing_final_newline`, `unused_import` (`AUTO_FIXABLE_RULES` in `ticketforge/resolve.py`). An error finding (a file that does not compile) is not auto-fixable, so a change that does not compile cannot be repaired by looping: after 3 attempts the run exits `3`.
* **A rejected patch is reported, not enforced.** When a plan patch is rejected, `plan_changes_applied` records it in `gate.json` as a non-blocking check, so the gate never refuses a run for a rejected patch.
* **The `investigate` stage only reads Python files** and the sandbox is a plain copy of the repository: no dependency graph beyond `ast`, no history, no tests of the original repository.

## License

MIT — see `pyproject.toml`.