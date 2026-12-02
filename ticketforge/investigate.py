"""`ticketforge investigate` — Codebase Wisdom: keyword search + ranking."""

from __future__ import annotations

import os
import re
import sys
from pathlib import Path

from .common import UsageError, keywords_of, load_ticket, python_files_under, write_json

MAX_EXCERPTS_PER_FILE = 5
MAX_FILES = 10


def search_repo(ticket: dict, repo: Path) -> list[dict]:
    keywords = keywords_of(ticket)
    if not keywords:
        raise UsageError("investigate: no searchable keywords in ticket")
    candidates: list[Path] = python_files_under(repo)
    # also markdown docs, they often hold the design
    for dirpath, dirnames, filenames in os.walk(repo):
        dirnames[:] = [d for d in dirnames if d not in {".git", "__pycache__", ".venv", "venv", "node_modules"}]
        for name in sorted(filenames):
            if name.endswith(".md"):
                candidates.append(Path(dirpath) / name)
    candidates = sorted(set(candidates))

    ranked: list[dict] = []
    for path in candidates:
        try:
            text = path.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        lines = text.splitlines()
        hits: dict[str, int] = {}
        excerpts: list[dict] = []
        for n, line in enumerate(lines, start=1):
            low = line.lower()
            matched = [kw for kw in keywords if re.search(rf"\b{re.escape(kw)}\b", low)]
            for kw in matched:
                hits[kw] = hits.get(kw, 0) + 1
            if matched and len(excerpts) < MAX_EXCERPTS_PER_FILE:
                excerpts.append({"line": n, "text": line.strip()[:200], "keywords": matched})
        score = sum(hits.values())
        if score:
            ranked.append(
                {
                    "file": str(path.relative_to(repo)),
                    "score": score,
                    "keywords": sorted(hits),
                    "excerpts": excerpts,
                }
            )
    ranked.sort(key=lambda r: (-r["score"], r["file"]))
    return ranked[:MAX_FILES]


def render_investigation(ticket: dict, ranked: list[dict], repo: Path) -> str:
    out = [f"# Investigation — {ticket['id']}: {ticket['title']}", ""]
    out.append(f"Ticket source: `{ticket.get('source', 'ticket.json')}`")
    out.append(f"Repository searched: `{repo}`")
    out.append(f"Keywords: {', '.join(keywords_of(ticket))}")
    out.append("")
    if not ranked:
        out.append("No relevant files found by keyword search.")
        return "\n".join(out) + "\n"
    out.append("## Relevant files (ranked)")
    out.append("")
    for entry in ranked:
        out.append(f"### {entry['file']} (score {entry['score']})")
        out.append(f"Keywords matched: {', '.join(entry['keywords'])}")
        out.append("")
        for exc in entry["excerpts"]:
            out.append(f"- L{exc['line']}: `{exc['text']}`")
        out.append("")
    out.append("## Suggested focus")
    out.append("")
    for entry in ranked[:3]:
        out.append(f"- Start from `{entry['file']}` — strongest keyword overlap.")
    return "\n".join(out) + "\n"


def cmd_investigate(ticket_path: str, repo: str, out_path: str | None = None) -> dict:
    ticket = load_ticket(ticket_path)
    repo_path = Path(repo)
    if not repo_path.is_dir():
        raise UsageError(f"investigate: repo not found: {repo}")
    ranked = search_repo(ticket, repo_path)
    dest = Path(out_path) if out_path else Path("investigation.md")
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(render_investigation(ticket, ranked, repo_path), encoding="utf-8")
    write_json(dest.with_suffix(".json"),
               {"ticket": {"id": ticket["id"], "title": ticket["title"]},
                "repo": str(repo_path), "files": ranked})
    return {"ticket": ticket, "ranked": ranked, "investigation": str(dest)}


def main(argv: list[str]) -> int:
    import argparse

    p = argparse.ArgumentParser(prog="ticketforge investigate")
    p.add_argument("--ticket", required=True)
    p.add_argument("--repo", required=True)
    p.add_argument("--out", default=None)
    args = p.parse_args(argv)
    try:
        result = cmd_investigate(args.ticket, args.repo, args.out)
    except UsageError as exc:
        print(f"investigate: {exc}", file=sys.stderr)
        return 2
    print(f"investigate: {len(result['ranked'])} relevant file(s) for {result['ticket']['id']}")
    for entry in result["ranked"]:
        print(f"  {entry['score']:3d}  {entry['file']}")
    print(f"investigate: wrote {result['investigation']}")
    return 0
