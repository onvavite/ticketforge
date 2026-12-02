"""`ticketforge pr` — branch + commit + PR, 100% via the GitHub API (`gh api`).

No local `git push` is ever used: blobs / trees / commits / refs are created
through the Git Database API, then a pull request is opened.
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path

from .common import TicketForgeError, UsageError, load_ticket, run_cmd


def gh_api(method: str, path: str, payload: dict | None = None) -> dict:
    argv = ["gh", "api", "--method", method, path]
    if payload is not None:
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as tmp:
            json.dump(payload, tmp)
            tmp_name = tmp.name
        argv += ["--input", tmp_name]
        try:
            proc = subprocess.run(argv, capture_output=True, text=True, timeout=120, check=False)
        finally:
            Path(tmp_name).unlink(missing_ok=True)
    else:
        proc = subprocess.run(argv, capture_output=True, text=True, timeout=120, check=False)
    if proc.returncode != 0:
        raise TicketForgeError(f"gh api {method} {path} failed: {proc.stderr.strip()}")
    if not proc.stdout.strip():
        return {}
    try:
        return json.loads(proc.stdout)
    except json.JSONDecodeError:
        return {"raw": proc.stdout}


def parse_github_remote(repo: Path) -> tuple[str, str]:
    proc = run_cmd(["git", "-C", str(repo), "remote", "get-url", "origin"], timeout=30)
    if proc.returncode != 0:
        raise UsageError(f"pr: no git 'origin' remote in {repo} — cannot determine owner/repo")
    url = proc.stdout.strip()
    m = re.search(r"github\.com[/:]([^/]+)/([^/]+?)(?:\.git)?$", url)
    if not m:
        raise UsageError(f"pr: origin remote is not a github.com URL: {url}")
    return m.group(1), m.group(2)


def changed_files(repo: Path) -> list[tuple[str, str]]:
    """[(relpath, status)] for modified / added / deleted files vs HEAD."""
    proc = run_cmd(["git", "-C", str(repo), "status", "--porcelain",
                    "--untracked-files=normal"], timeout=60)
    if proc.returncode != 0:
        raise TicketForgeError(f"pr: git status failed in {repo}: {proc.stderr.strip()}")
    out = []
    for line in proc.stdout.splitlines():
        status, path = line[:2], line[3:].strip().strip('"')
        if "->" in path:  # rename: take the new name
            path = path.split("->", 1)[1].strip()
        full = repo / path
        if full.is_dir():
            continue
        if "__pycache__" in Path(path).parts:
            continue
        out.append((path, status.strip()))
    return out


def cmd_pr(ticket_path: str, branch: str, repo: str) -> dict:
    ticket = load_ticket(ticket_path)
    repo_path = Path(repo)
    if not repo_path.is_dir():
        raise UsageError(f"pr: repo not found: {repo}")
    if not re.match(r"^[A-Za-z0-9][A-Za-z0-9._/-]*$", branch):
        raise UsageError(f"pr: invalid branch name: {branch!r}")
    owner, name = parse_github_remote(repo_path)
    base_info = gh_api("GET", f"repos/{owner}/{name}")
    base_branch = base_info.get("default_branch", "main")
    base_ref = gh_api("GET", f"repos/{owner}/{name}/git/ref/heads/{base_branch}")
    base_sha = base_ref["object"]["sha"]

    existing = subprocess.run(
        ["gh", "api", f"repos/{owner}/{name}/git/ref/heads/{branch}"],
        capture_output=True, text=True, timeout=60, check=False,
    )
    if existing.returncode == 0:
        raise TicketForgeError(f"pr: branch '{branch}' already exists on {owner}/{name}")

    files = changed_files(repo_path)
    if not files:
        raise TicketForgeError("pr: nothing to commit — working tree is clean")

    tree_entries = []
    for rel, status in files:
        if "D" in status:
            tree_entries.append({"path": rel, "mode": "100644", "type": "blob", "sha": None})
            continue
        data = (repo_path / rel).read_bytes()
        try:
            text = data.decode("utf-8")
            blob = gh_api("POST", f"repos/{owner}/{name}/git/blobs",
                          {"content": text, "encoding": "utf-8"})
        except UnicodeDecodeError:
            import base64

            blob = gh_api("POST", f"repos/{owner}/{name}/git/blobs",
                          {"content": base64.b64encode(data).decode(), "encoding": "base64"})
        tree_entries.append({"path": rel, "mode": "100644", "type": "blob", "sha": blob["sha"]})

    tree = gh_api("POST", f"repos/{owner}/{name}/git/trees",
                  {"base_tree": base_sha, "tree": tree_entries})
    author = run_cmd(["git", "-C", str(repo_path), "config", "user.name"], timeout=30).stdout.strip() or "onvavite"
    email = run_cmd(["git", "-C", str(repo_path), "config", "user.email"], timeout=30).stdout.strip() or "onvavite@gmail.com"
    title = f"{ticket['id']}: {ticket['title']}"
    commit = gh_api("POST", f"repos/{owner}/{name}/git/commits",
                    {"message": title, "tree": tree["sha"], "parents": [base_sha],
                     "author": {"name": author, "email": email}})
    gh_api("POST", f"repos/{owner}/{name}/git/refs",
           {"ref": f"refs/heads/{branch}", "sha": commit["sha"]})
    body_lines = [f"TicketForge — {ticket['id']}: {ticket['title']}", "",
                  "Acceptance criteria:"]
    body_lines += [f"- [ ] {c}" for c in ticket["acceptance_criteria"]]
    pr = gh_api("POST", f"repos/{owner}/{name}/pulls",
                {"title": title, "head": branch, "base": base_branch,
                 "body": "\n".join(body_lines)})
    return {
        "ticket": ticket,
        "branch": branch,
        "commit_sha": commit["sha"],
        "pr_url": pr.get("html_url", ""),
        "pr_number": pr.get("number"),
        "files": [f for f, _ in files],
    }


def main(argv: list[str]) -> int:
    import argparse

    p = argparse.ArgumentParser(prog="ticketforge pr")
    p.add_argument("--ticket", required=True)
    p.add_argument("--branch", required=True)
    p.add_argument("--repo", required=True)
    args = p.parse_args(argv)
    try:
        result = cmd_pr(args.ticket, args.branch, args.repo)
    except UsageError as exc:
        print(f"pr: {exc}", file=sys.stderr)
        return 2
    except TicketForgeError as exc:
        print(f"pr: {exc}", file=sys.stderr)
        return 1
    print(f"pr: branch {result['branch']} @ {result['commit_sha'][:7]}")
    print(f"pr: {result['pr_url']}")
    return 0
