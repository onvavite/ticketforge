"""`ticketforge plan` — turn a ticket + investigation into plan.md."""

from __future__ import annotations

import sys
from pathlib import Path

from .common import UsageError, load_ticket

CHANGE_STEPS = {
    "add-cli-flag": [
        "Add the `--{flag}` argument to the `{command}` sub-parser in `{target_file}`.",
        "Branch the `{command}` handler on the flag: JSON output when set, plain output otherwise.",
        "Verify `import json` is present; add it if missing.",
        "Compile-check the modified file and run the target test-suite.",
    ],
    "add-function": [
        "Append `{function_name}` to `{target_file}`.",
        "Wire the new function into its call site if `call_site` is given, otherwise keep it importable.",
        "Compile-check the modified file and run the target test-suite.",
    ],
    "add-validation": [
        "Insert the validation guard at the top of `{function_name}` in `{target_file}`.",
        "Confirm the guard raises the documented error on invalid input and passes valid input through.",
        "Compile-check the modified file and run the target test-suite.",
    ],
}


def cmd_plan(ticket_path: str, investigation_path: str, out_path: str | None = None) -> dict:
    ticket = load_ticket(ticket_path)
    inv = Path(investigation_path)
    if not inv.is_file():
        raise UsageError(f"plan: investigation file not found: {investigation_path}")
    investigation = inv.read_text(encoding="utf-8")
    ranked_files = [
        line[4:].split(" (score")[0]
        for line in investigation.splitlines()
        if line.startswith("### ")
    ]
    change_type = str(ticket.get("change_type", "add-function"))
    target_file = str(ticket.get("target_file", ranked_files[0] if ranked_files else "TBD"))
    template = CHANGE_STEPS.get(change_type, CHANGE_STEPS["add-function"])
    ctx = {
        "flag": str(ticket.get("flag", "--json")).lstrip("-"),
        "command": str(ticket.get("command", "")),
        "target_file": target_file,
        "function_name": str(ticket.get("function_name", "")),
    }
    steps = [s.format(**ctx) for s in template]

    tests = [
        f"Add `tests/test_{ticket['id'].lower().replace('-', '_')}.py` covering the new behaviour.",
        "Cover every acceptance criterion:",
    ] + [f"  - {c}" for c in ticket["acceptance_criteria"]] + [
        "Run the full target test-suite (`python -m unittest discover -s tests -v`).",
    ]

    dest = Path(out_path) if out_path else Path("plan.md")
    dest.parent.mkdir(parents=True, exist_ok=True)
    doc = [
        f"# Plan — {ticket['id']}: {ticket['title']}",
        "",
        f"Ticket source: `{ticket.get('source', 'ticket.json')}`",
        f"Change type: `{change_type}`",
        "",
        "## Steps",
        "",
    ]
    doc += [f"{i}. {s}" for i, s in enumerate(steps, start=1)]
    doc += [
        "",
        "## Files to modify",
        "",
        f"- `{target_file}` (primary)",
    ]
    for f in ranked_files[1:3]:
        doc.append(f"- `{f}` (reference — see investigation)")
    doc += ["", "## Tests to add", ""]
    doc += [f"- {t}" for t in tests]
    doc += ["", "## Risks", "", "- Flag/behaviour must stay backward compatible (default output unchanged)."]
    dest.write_text("\n".join(doc) + "\n", encoding="utf-8")
    return {"ticket": ticket, "plan": str(dest), "steps": steps, "target_file": target_file}


def main(argv: list[str]) -> int:
    import argparse

    p = argparse.ArgumentParser(prog="ticketforge plan")
    p.add_argument("--ticket", required=True)
    p.add_argument("--investigation", required=True)
    p.add_argument("--out", default=None)
    args = p.parse_args(argv)
    try:
        result = cmd_plan(args.ticket, args.investigation, args.out)
    except UsageError as exc:
        print(f"plan: {exc}", file=sys.stderr)
        return 2
    print(f"plan: {len(result['steps'])} step(s), target `{result['target_file']}`")
    print(f"plan: wrote {result['plan']}")
    return 0
