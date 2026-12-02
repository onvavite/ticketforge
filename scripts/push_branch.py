"""Push a local directory tree onto a GitHub branch using ONLY `gh api`.

No `git clone`, no `git push`: blobs / trees / commits / refs go through the
Git Database API. Used to publish a branch from a workspace that must never
push with local git.

Usage:
    python3 scripts/push_branch.py --repo onvavite/ticketforge \\
        --branch pipeline --base <main-sha> --dir . \\
        --message "pipeline: full TicketForge implementation"

Only files under --dir are considered; __pycache__ / *.pyc / .git are skipped.
Files identical to the base tree are reused (no new blob).
"""

from __future__ import annotations

import argparse
import base64
import json
import subprocess
from pathlib import Path

SKIP_DIRS = {"__pycache__", ".git", ".venv", "venv", "node_modules", ".ticketforge",
             ".pytest_cache", ".ruff_cache", ".mypy_cache"}
SKIP_SUFFIXES = {".pyc", ".pyo"}


def gh_api(method: str, path: str, payload: dict | None = None) -> dict:
    argv = ["gh", "api", "--method", method, path]
    tmp = None
    if payload is not None:
        import tempfile

        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as fh:
            json.dump(payload, fh)
            tmp = fh.name
        argv += ["--input", tmp]
    try:
        proc = subprocess.run(argv, capture_output=True, text=True, timeout=180, check=False)
    finally:
        if tmp is not None:
            Path(tmp).unlink(missing_ok=True)
    if proc.returncode != 0:
        raise RuntimeError(f"gh api {method} {path} failed: {proc.stderr.strip()}")
    return json.loads(proc.stdout) if proc.stdout.strip() else {}


def collect_files(root: Path) -> dict[str, bytes]:
    out: dict[str, bytes] = {}
    for path in sorted(root.rglob("*")):
        if not path.is_file():
            continue
        if path.suffix in SKIP_SUFFIXES:
            continue
        if any(part in SKIP_DIRS for part in path.relative_to(root).parts):
            continue
        out[str(path.relative_to(root))] = path.read_bytes()
    return out


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="push_branch.py")
    p.add_argument("--repo", required=True, help="owner/name")
    p.add_argument("--branch", required=True)
    p.add_argument("--base", required=True, help="base commit SHA")
    p.add_argument("--dir", default=".", help="local directory to push")
    p.add_argument("--message", required=True)
    args = p.parse_args(argv)
    owner, name = args.repo.split("/", 1)
    root = Path(args.dir)

    tree = gh_api("GET", f"repos/{owner}/{name}/git/trees/{args.base}?recursive=1")
    base_blobs = {e["path"]: e["sha"] for e in tree.get("tree", []) if e["type"] == "blob"}

    files = collect_files(root)
    entries: list[dict] = []
    n_new = n_changed = n_same = 0
    for rel, data in files.items():
        if rel in base_blobs:
            try:
                cur = gh_api("GET", f"repos/{owner}/{name}/git/blobs/{base_blobs[rel]}")
                cur_bytes = base64.b64decode(cur["content"]) if cur.get("encoding") == "base64" else cur["content"].encode()
                if cur_bytes == data:
                    n_same += 1
                    continue
            except RuntimeError:
                pass  # fall through: treat as changed
            n_changed += 1
        else:
            n_new += 1
        try:
            text = data.decode("utf-8")
            blob = gh_api("POST", f"repos/{owner}/{name}/git/blobs",
                          {"content": text, "encoding": "utf-8"})
        except UnicodeDecodeError:
            blob = gh_api("POST", f"repos/{owner}/{name}/git/blobs",
                          {"content": base64.b64encode(data).decode(), "encoding": "base64"})
        entries.append({"path": rel, "mode": "100644", "type": "blob", "sha": blob["sha"]})

    if not entries:
        print("push_branch: nothing changed vs base — no commit created")
        return 0
    new_tree = gh_api("POST", f"repos/{owner}/{name}/git/trees",
                      {"base_tree": args.base, "tree": entries})
    author = {"name": "onvavite", "email": "onvavite@gmail.com"}
    commit = gh_api("POST", f"repos/{owner}/{name}/git/commits",
                    {"message": args.message, "tree": new_tree["sha"],
                     "parents": [args.base], "author": author})
    try:
        gh_api("POST", f"repos/{owner}/{name}/git/refs",
               {"ref": f"refs/heads/{args.branch}", "sha": commit["sha"]})
        print(f"push_branch: created branch {args.branch} @ {commit['sha'][:7]}")
    except RuntimeError:
        gh_api("PATCH", f"repos/{owner}/{name}/git/refs/heads/{args.branch}",
               {"sha": commit["sha"], "force": False})
        print(f"push_branch: updated branch {args.branch} @ {commit['sha'][:7]}")
    print(f"push_branch: {n_new} new, {n_changed} changed, {n_same} unchanged "
          f"({len(entries)} blobs, tree {new_tree['sha'][:7]})")
    print(f"push_branch: https://github.com/{owner}/{name}/tree/{args.branch}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
