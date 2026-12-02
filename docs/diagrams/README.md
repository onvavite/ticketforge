# Diagrams

Rendered diagrams for the README and the docs. Every diagram has a
Mermaid source (`.mmd`, the source of truth) and a render (`.svg` for the
README, `.jpg` as a fallback). No diagram is hand-drawn: the renders are
produced from the `.mmd` files, and the `.mmd` files use only names that
exist in the repo (modules, artifacts, workflows — see
`../architecture.md` and `../pipeline.md`).

| File | What it shows |
| --- | --- |
| `pipeline.mmd` / `pipeline.svg` / `pipeline.jpg` | Ticket → merge, the 11 stages, the gate diamond, the resolve loop |
| `architecture.mmd` / `architecture.svg` / `architecture.jpg` | Factory architecture: CLI, core package, evidence, CI, Qodo |

## Re-render

```bash
python3 render.py .
```

`render.py` sends each `.mmd` to the public Mermaid renderer at
mermaid.ink (no account, no key, no cost) and writes the `.svg` and
`.jpg` next to it. It strips the Font Awesome `@import` from the SVG —
our diagrams use no Font Awesome icons, and GitHub strips external
imports from SVGs rendered in `<img>` tags anyway. The script prints
the HTTP status and byte size of every output, and exits non-zero if
any render fails or returns a non-SVG / non-JPEG body.

Verified renders (2 Dec 2026):

| File | Bytes | Size (px) |
| --- | --- | --- |
| `architecture.svg` | 58,205 | 1413 × 2652 |
| `architecture.jpg` | 235,096 | 1413 × 2652 |
| `pipeline.svg` | 22,574 | 2212 × 358 |
| `pipeline.jpg` | 60,649 | 1904 × 325 |

## Contract

The diagrams follow the brief contract (see `../pipeline.md`):
CLI `python -m ticketforge <cmd> --out <path>`; exit codes 0 ok,
2 usage error, 1 pipeline failure, 3 gate refused; artifacts
`ticket.json`, `investigation.md`, `gate-verdict.json`,
`monitor-report.json`; gate: valid High/Medium block, Low report-only,
coverage ≥ 0.80.
