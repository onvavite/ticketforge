# TicketForge

TicketForge is a complete software factory in pure Python standard library: it carries a single ticket from intake to a merge-ready pull request description, with no third-party dependency and no network call. Every stage writes its artifacts into one working directory, so the whole run is reproducible, inspectable and testable.

## The arc: ten stages

1. **Intake** — parse a ticket (JSON file or Markdown text), normalise and validate it, write `ticket.json`.
2. **Investigate** (*Codebase Wisdom*) — index the `*.py` files of the repository with `ast`, extract its definitions, search it with the ticket words, write `investigation.json` / `investigation.md`.
3. **Plan** — build a numbered plan whose steps each carry `files`, a description and acceptance criteria; write `plan.json` / `plan.md`.
4. **Implement** — snapshot the repository into `<workdir>/repo` (the original is never modified) and apply the declarative patches of the plan; write `changes.json`.
5. **Testgen** — generate one `unittest` file per touched module, named after the acceptance criteria, then run them; write `test_results.json`.
6. **Review** — run a deterministic local review (compile check, long lines, `TODO` markers, bare `except:`, unused imports) and render the **Qodo handoff** an external reviewer starts from: `review.json`, `review.md`, `qodo_handoff.md`.
7. **Quality gate** — compute the verdict, never write it by hand: PASS only with no error finding, no failing test and a score `>= 80`; write `gate.json` / `gate.md`.
8. **Pull request** — build the PR description (title, summary, plan, test results, gate verdict, checklist) and save `pr.md`. No GitHub call, no network.
9. **Resolve** — only when the gate refused: fix, re-test, re-review, re-gate, at most **3 attempts**; write `resolve.json`.
10. **Monitor** — synthetic checks (artifacts present, package imports, `--help` answers, sandbox compiles, generated tests pass, gate verdict, journal written); write `monitor.json` / `monitor.md`.

```mermaid
flowchart TD
    subgraph prepare["Prepare"]
        A["1 · intake<br/>ticket.json"] --> B["2 · investigate<br/>Codebase Wisdom<br/>investigation.json"]
        B --> C["3 · plan<br/>plan.json / plan.md"]
    end
    subgraph build["Build"]
        C --> D["4 · implement<br/>snapshot + patches<br/>changes.json"]
        D --> E["5 · testgen<br/>tests/test_*.py<br/>test_results.json"]
        E --> F["6 · review<br/>review.json + qodo_handoff.md"]
        F --> G{"7 · quality gate<br/>score >= 80 & no error & no failure"}
    end
    subgraph deliver["Deliver"]
        G -- "PASS" --> H["8 · pull request<br/>pr.md"]
        G -- "REFUSED" --> I["9 · resolve loop<br/>max 3 attempts"]
        I -- "still refused" --> J["exit 3"]
        I -- "repaired" --> G
        H --> K["10 · monitor<br/>monitor.json / monitor.md"]
        J --> K
    end
```

## Installation

TicketForge needs **Python >= 3.10** and nothing else: the whole package is standard
library (`argparse`, `ast`, `py_compile`, `unittest`, `pathlib`).

```bash
# from the repository root
python3 -m ticketforge --help          # no install step, no dependency
python3 -m unittest discover -s tests  # run the test suite

# optional: a real install
pip install .
```

## Command line

```bash
# global options: --workdir DIR (default .ticketforge) and --json
python3 -m ticketforge --help
python3 -m ticketforge --version

# the whole arc, one command: intake -> ... -> monitor
python3 -m ticketforge run --ticket examples/tickets/001-bug-login.json --repo demo_app --workdir /tmp/tf-demo

# one stage at a time, on the same working directory
python3 -m ticketforge intake    --ticket examples/tickets/001-bug-login.json --workdir /tmp/tf-demo
python3 -m ticketforge investigate --repo demo_app --workdir /tmp/tf-demo
python3 -m ticketforge plan        --workdir /tmp/tf-demo
python3 -m ticketforge implement   --workdir /tmp/tf-demo
python3 -m ticketforge testgen     --workdir /tmp/tf-demo
python3 -m ticketforge review      --workdir /tmp/tf-demo
python3 -m ticketforge gate        --workdir /tmp/tf-demo
python3 -m ticketforge pr          --workdir /tmp/tf-demo
python3 -m ticketforge resolve     --max-attempts 3 --workdir /tmp/tf-demo
python3 -m ticketforge monitor     --workdir /tmp/tf-demo

# machine readable output
python3 -m ticketforge gate --workdir /tmp/tf-demo --json
```

Sub-commands: `intake`, `investigate`, `plan`, `implement`, `testgen`, `review`,
`gate`, `pr`, `resolve`, `monitor`, `run`. Every one of them answers `--help`.

### Exit codes

| Code | Constant | Meaning |
| --- | --- | --- |
| `0` | `EXIT_OK` | every stage ran and the quality gate passed |
| `1` | `EXIT_ERROR` | a stage failed, or the monitoring found a broken delivery |
| `2` | `EXIT_USAGE` | usage error: unknown command, missing required option |
| `3` | `EXIT_GATE_REFUSED` | the gate still refuses the change after the resolve loop |

## Tests

```bash
python3 -m unittest discover -s tests        # 315+ tests, standard library only
python3 -m unittest discover -s tests -v     # verbose
python3 -m unittest tests.test_run tests.test_cli
```

`tests/test_cli.py` drives the CLI through `subprocess` (`python -m ticketforge
...`) on disposable `tempfile` working directories, so no test writes inside the
repository. Continuous integration runs the same command on Python 3.10, 3.11
and 3.12 (see `.github/workflows/tests.yml`).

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
├── tests/                  the unittest suite (stdlib only)
├── examples/tickets/       001-bug-login.json, 002-feature-export.json, 003-docs-readme.json
├── demo_app/               the demo repository the factory is demonstrated on
├── .github/workflows/      tests.yml, gate.yml, monitor.yml
└── pyproject.toml
```

## Continuous integration

* **`tests.yml`** — on every push and pull request, run the suite on Python 3.10, 3.11 and 3.12.
* **`gate.yml`** — on every pull request, run the tests then a complete pipeline run on `examples/tickets/001-bug-login.json`; the job fails when the exit code is `3` (gate refused) or `1` (error).
* **`monitor.yml`** — every day at 09:00 UTC (or on demand), run the synthetic monitoring on the last working directory.

## License

MIT — see `pyproject.toml`.