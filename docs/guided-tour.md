# Guided tour

A 5-minute walk through TicketForge, in the order a reviewer should read it. Start at the top, follow the links, end with a run.

## Stop 1 — The idea (2 min)

Read the [README](../README.md): one paragraph, one diagram. TicketForge turns a GitHub issue into a merged PR through a pipeline of small agents, with a verification step at every stage and a hard quality gate before merge.

**Question to answer before moving on:** what does "verify at every stage" buy that a single final review doesn't? (Answer: a bad plan is caught before code exists; a bad diff is caught before tests run.)

## Stop 2 — The pipeline (1 min)

Read [pipeline.md](pipeline.md): 11 stages, each with its input, its verification, and its evidence artifact. Note the two hard gates (quality gate, merge conditions) and the resolver loop between them.

Then look at [verification-diagram.md](verification-diagram.md) — the same pipeline as a Mermaid flowchart, with every verification diamond highlighted.

## Stop 3 — The architecture (1 min)

Read [architecture.md](architecture.md): one Python package, one module per stage, evidence files as the interface between stages, CI in three workflows, Qodo config in `qodo/`.

**Key design decision:** stages communicate through evidence files, not in-process calls — so any stage is replayable and the gate is recomputable from evidence alone.

## Stop 4 — The rules (30 s)

Read [AGENTS.md](../AGENTS.md) (factory rules) and [SKILL.md](../SKILL.md) (how to invoke the factory). The binding rules in one line each: verify before you claim; evidence or it didn't happen; High/Medium block, Low reports; stdlib first; 0 $.

## Stop 5 — The demo (30 s)

Look at `examples/demo-app/` — the small app the factory works on first. Every pipeline change is exercised end-to-end against it before touching a real ticket.

## Stop 6 — Run it (hands-on)

```bash
python -m ticketforge run --ticket 42 --dry-run --out evidence/runs/<run-id>/   # intake + investigate + plan, no writes
python -m ticketforge run --ticket 42 --out evidence/runs/<run-id>/            # full pipeline
```

Check the evidence afterwards: `evidence/runs/<run-id>/` — `ticket.json`, `plan.md`, `tests.xml`, `review.json`, `gate-verdict.json`.

## Where to go next

- Contributing / extending a stage → [architecture.md](architecture.md) + [AGENTS.md](../AGENTS.md) rule 6 (small, typed, tested).
- CI and monitoring → `.github/workflows/` (`tests.yml`, `gate.yml`, `monitor.yml`).
- Qodo review setup → `qodo/` (config + approval-label contract).
