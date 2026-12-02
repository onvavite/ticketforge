# Diagrams

Rendered diagrams for the README. Every diagram has a Mermaid source (`.mmd`,
the source of truth) and a render (`.svg` for the README, `.jpg` as a fallback).
No diagram is hand-drawn: the renders are produced from the `.mmd` files, and the
`.mmd` files use only names that exist in this repository — stage names, module
names, artifact names and workflow names, all readable in `ticketforge/`,
`.github/workflows/` and the stage modules' writers. The hero banner
(`hero.svg`) is the one hand-written SVG: it is text-only and self-contained.

| File | What it shows |
| --- | --- |
| `pipeline.mmd` / `pipeline.svg` / `pipeline.jpg` | The ten stages from ticket to merge-ready pull request: the three phases (prepare, build, deliver), the gate diamond with its three blocking checks, the resolve loop and `exit 3` |
| `architecture.mmd` / `architecture.svg` / `architecture.jpg` | The factory architecture: the CLI, the core package (one node per module), the evidence artifacts of the working directory, the CI workflows and the Qodo handoff |
| `hero.svg` | Text banner for the top of the README — title, tagline, the ten stage names, and what the project runs on |

## Re-render

```bash
python3 render.py .
```

`render.py` sends each `.mmd` to the public Mermaid renderer at
[mermaid.ink](https://mermaid.ink) (no account, no key, no cost) and writes the
`.svg` and `.jpg` next to it. It strips the Font Awesome `@import` from the SVG —
the diagrams use no Font Awesome icons, and GitHub strips external imports from
SVGs rendered in `<img>` tags anyway. The script prints the HTTP status and byte
size of every output and exits non-zero if a render fails or returns a body that
is not an SVG / not a JPEG, so a broken render is never mistaken for a good one.

It is documentation tooling only: it does not import or run the `ticketforge`
package and does not touch the test suite.

Verified renders (2 Dec 2026):

| File | Bytes | Size (px) |
| --- | --- | --- |
| `pipeline.svg` | 27,608 | 2496 × 444 |
| `pipeline.jpg` | 76,781 | 1904 × 339 |
| `architecture.svg` | 71,790 | 1718 × 3268 |
| `architecture.jpg` | 342,332 | 1718 × 3268 |

## Contract

The diagrams follow the code, which is the only source of truth here:

- CLI: `python -m ticketforge <command> [--workdir DIR] [--json]` — eleven
  sub-commands (`intake`, `investigate`, `plan`, `implement`, `testgen`,
  `review`, `gate`, `pr`, `resolve`, `monitor`, `run`), `--workdir` defaults to
  `.ticketforge`.
- Exit codes: `0` ok, `1` error, `2` usage, `3` quality gate refused
  (`ticketforge/common.py`).
- Artifacts, all in the working directory: `ticket.json`,
  `investigation.json` / `investigation.md`, `plan.json` / `plan.md`,
  `changes.json`, `tests/test_*.py`, `test_results.json`, `review.json` /
  `review.md`, `qodo_handoff.md`, `gate.json` / `gate.md`, `pr.md`,
  `resolve.json`, `monitor.json` / `monitor.md`, plus `pipeline_report.json` /
  `pipeline_report.md` and `journal.jsonl`.
- Gate (`ticketforge/gate.py`): `PASS` only with no error finding in the local
  review, no failing or erroring generated test, and a score `>= 80`. The score
  is `100 − 10×error − 5×warning − 1×info − 40×failed_ratio`, clamped to 0..100.
- `review.py` writes the Qodo handoff file; no Qodo review has run on this
  repository, and the diagram says so rather than implying otherwise.