"""`ticketforge monitor` — synthetic check: dry-run end-to-end + heartbeat.

The dry run copies the target tree to a temp dir and runs the full factory
(intake -> investigate -> plan -> implement -> testgen -> review) against a
synthetic `add-function` ticket there, so the real target is never touched.
"""

from __future__ import annotations

import shutil
import sys
import tempfile
import time
from datetime import UTC, datetime
from pathlib import Path

from .common import TicketForgeError, run_cmd, write_json
from .implement import cmd_implement
from .intake import cmd_intake
from .investigate import cmd_investigate
from .plan import cmd_plan
from .review import cmd_review, measure_coverage
from .testgen import cmd_testgen

SYNTHETIC_TICKET = """---
id: TF-MONITOR
title: Monitor synthetic check — add health_check function
change_type: add-function
target_file: {target_file}
function_name: health_check
function_body: |
  def health_check():
      \"\"\"Synthetic monitor probe — must return True.\"\"\"
      return True
acceptance_criteria:
  - "health_check() returns True"
  - "existing tests still pass"
---

Synthetic ticket used by `ticketforge monitor` for its dry run. Never merged.
"""


def _run_tests(target: Path) -> tuple[bool, str]:
    if not (target / "tests").is_dir():
        return True, "no tests directory — skipped"
    proc = run_cmd([sys.executable, "-m", "unittest", "discover", "-s", "tests", "-t", "."],
                   cwd=target, timeout=300)
    ok = proc.returncode == 0
    tail = (proc.stderr or proc.stdout).strip().splitlines()[-1] if (proc.stderr or proc.stdout).strip() else ""
    return ok, tail


def cmd_monitor(target: str, out_path: str | None = None) -> dict:
    target_dir = Path(target)
    if not target_dir.is_dir():
        raise TicketForgeError(f"monitor: target not found: {target}")
    started = time.time()
    now = datetime.now(UTC).isoformat()
    steps: list[dict] = []

    def step(name: str, fn):
        t0 = time.time()
        try:
            fn()
            steps.append({"step": name, "ok": True, "duration_s": round(time.time() - t0, 2)})
        except Exception as exc:  # noqa: BLE001 — monitor must report, not crash
            steps.append({"step": name, "ok": False, "error": str(exc),
                          "duration_s": round(time.time() - t0, 2)})

    # 1. CLI heartbeat
    step("cli_heartbeat", lambda: _check_cli())
    # 2. dry run on a disposable copy
    with tempfile.TemporaryDirectory(prefix="tf-monitor-") as tmp:
        copy = Path(tmp) / "target"
        shutil.copytree(target_dir, copy, ignore=shutil.ignore_patterns(".git", "__pycache__", ".ticketforge"))
        py_files = [p for p in copy.rglob("*.py") if "tests" not in p.parts]
        if not py_files:
            raise TicketForgeError("monitor: no Python file in target to dry-run against")
        target_file = str(py_files[0].relative_to(copy))
        ticket_md = Path(tmp) / "ticket.md"
        ticket_md.write_text(SYNTHETIC_TICKET.format(target_file=target_file), encoding="utf-8")
        work = Path(tmp) / "work"
        work.mkdir()
        ctx: dict = {}

        def _intake():
            ctx.update(cmd_intake(str(ticket_md), str(work)))

        def _investigate():
            ctx.update(cmd_investigate(ctx["ticket_json"], str(copy), str(work / "investigation.md")))

        def _plan():
            ctx.update(cmd_plan(ctx["ticket_json"], str(work / "investigation.md"), str(work / "plan.md")))

        def _implement():
            ctx.update(cmd_implement(ctx["ticket_json"], str(work / "plan.md"), str(copy)))

        def _testgen():
            ctx.update(cmd_testgen(ctx["ticket_json"], str(copy)))

        def _tests():
            ok, tail = _run_tests(copy)
            ctx["tests_pass"] = ok
            ctx["tests_tail"] = tail
            if not ok:
                raise TicketForgeError(f"dry-run tests failed: {tail}")

        def _review():
            ctx.update(cmd_review(str(copy), ctx["ticket_json"], str(work / "review.json")))

        for name, fn in [("dry_run_intake", _intake), ("dry_run_investigate", _investigate),
                         ("dry_run_plan", _plan), ("dry_run_implement", _implement),
                         ("dry_run_testgen", _testgen), ("dry_run_tests", _tests),
                         ("dry_run_review", _review)]:
            step(name, fn)

    # 3. real target: tests + coverage (read-only)
    tests_pass, tests_tail = _run_tests(target_dir)
    coverage, _ = measure_coverage(target_dir)
    steps.append({"step": "target_tests", "ok": tests_pass, "detail": tests_tail})
    steps.append({"step": "target_coverage", "ok": coverage >= 0.80,
                  "detail": f"coverage={coverage:.2f}"})

    all_ok = all(s["ok"] for s in steps)
    report = {
        "timestamp": now,
        "target": str(target_dir),
        "heartbeat": {"status": "ok" if all_ok else "degraded", "checked_at": now},
        "dry_run": {"steps": steps, "all_ok": all_ok},
        "tests_pass": tests_pass,
        "coverage": round(coverage, 4),
        "duration_s": round(time.time() - started, 2),
        "status": "ok" if all_ok else "degraded",
    }
    dest = Path(out_path) if out_path else Path("monitor-report.json")
    dest.parent.mkdir(parents=True, exist_ok=True)
    write_json(dest, report)
    return {"report": report, "monitor_report": str(dest)}


def _check_cli() -> None:
    proc = run_cmd([sys.executable, "-m", "ticketforge", "--help"], timeout=60)
    if proc.returncode != 0:
        raise TicketForgeError(f"ticketforge --help failed (exit {proc.returncode})")


def main(argv: list[str]) -> int:
    import argparse

    p = argparse.ArgumentParser(prog="ticketforge monitor")
    p.add_argument("--target", default=".")
    p.add_argument("--once", action="store_true",
                   help="run a single synthetic check pass and exit")
    p.add_argument("--out", default=None)
    args = p.parse_args(argv)
    try:
        result = cmd_monitor(args.target, args.out)
    except TicketForgeError as exc:
        print(f"monitor: {exc}", file=sys.stderr)
        return 1
    r = result["report"]
    print(f"monitor: status={r['status']} tests_pass={r['tests_pass']} coverage={r['coverage']:.2f}")
    for s in r["dry_run"]["steps"]:
        print(f"  [{'OK' if s['ok'] else 'FAIL'}] {s['step']}")
    print(f"monitor: wrote {result['monitor_report']}")
    return 0 if r["status"] == "ok" else 1
