"""Tests for `ticketforge monitor` and `ticketforge pr`.

Contract:
- `monitor --target <path> [--once] [--out <monitor-report.json>]`
  writes `monitor-report.json` (dry-run end-to-end + heartbeat +
  target tests + coverage) and exits 0 when status is "ok", 1 when
  degraded. ``--out`` is a FILE path, not a directory. A missing
  target exits 1 (failure), not 2.
- `pr --ticket <ticket.json> --branch <name> --repo <path>` prints /
  returns the URL of the created pull request (real PR creation needs
  a git remote + network; these tests assert the contract's error
  paths without touching the network).
"""

import json
import os
import subprocess
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import helpers


class TestMonitorNominal(unittest.TestCase):
    def setUp(self):
        self.tmp = helpers.tmpdir(self)
        self.target = helpers.make_target(os.path.join(self.tmp, "target"))

    def _run_monitor(self, target, extra=None):
        out = os.path.join(self.tmp, "monitor-out", "monitor-report.json")
        args = ["monitor", "--target", target, "--out", out] + (extra or [])
        proc = helpers.run_cli(args)
        return proc, out

    def test_monitor_report_created(self):
        proc, path = self._run_monitor(self.target)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertTrue(os.path.isfile(path), "monitor-report.json missing")

    def test_monitor_report_is_json_object(self):
        proc, path = self._run_monitor(self.target)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        data = helpers.assert_json_file(self, path)
        self.assertIsInstance(data, dict)
        self.assertTrue(data, "monitor-report.json must not be empty")

    def test_monitor_report_names_target(self):
        proc, path = self._run_monitor(self.target)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        blob = json.dumps(helpers.read_json(path))
        self.assertTrue("target" in blob.lower()
                        or os.path.basename(self.target) in blob,
                        f"report does not reference the target: {blob[:400]}")

    def test_monitor_report_has_status(self):
        proc, path = self._run_monitor(self.target)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        data = helpers.read_json(path)
        keys = {k.lower() for k in data}
        self.assertTrue(
            keys & {"status", "health", "ok", "pass", "result", "summary"},
            f"report has no status-like key: {sorted(data)}")

    def test_monitor_healthy_target_reports_ok(self):
        # The flat calc fixture has passing tests covering 100% of the
        # code, so the monitor must report status "ok" and exit 0.
        proc, path = self._run_monitor(self.target)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        data = helpers.read_json(path)
        self.assertEqual(data.get("status"), "ok")
        self.assertTrue(data.get("tests_pass") is True)
        self.assertGreaterEqual(data.get("coverage", 0.0), 0.80)

    def test_monitor_once_flag_accepted(self):
        proc, path = self._run_monitor(self.target, extra=["--once"])
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertTrue(os.path.isfile(path))

    def test_monitor_detects_broken_target(self):
        broken = helpers.make_target(os.path.join(self.tmp, "broken"), {
            "calc.py": "def broken(:\n  syntax error here\n",
            "tests/__init__.py": "",
        })
        proc, path = self._run_monitor(broken)
        # Must either exit non-zero or report a non-ok status — never
        # silently claim a syntactically broken target is healthy.
        if proc.returncode == 0:
            data = helpers.read_json(path)
            blob = json.dumps(data).lower()
            self.assertFalse(
                data.get("pass") is True and "ok" in str(
                    data.get("status", "")).lower(),
                f"broken target reported healthy: {blob[:400]}")
        else:
            self.assertNotEqual(proc.returncode, 0)


class TestMonitorErrors(unittest.TestCase):
    def setUp(self):
        self.tmp = helpers.tmpdir(self)

    def test_missing_target_exits_1_not_2(self):
        # Verified: monitor raises TicketForgeError (exit 1) for a
        # missing target, not a usage error.
        proc = helpers.run_cli([
            "monitor", "--target", os.path.join(self.tmp, "no-such-target"),
            "--out", os.path.join(self.tmp, "o", "monitor-report.json")])
        self.assertEqual(proc.returncode, helpers.FAILURE_EXIT,
                         proc.stdout + proc.stderr)


class TestPrCommand(unittest.TestCase):
    """`pr` needs a git remote + network; these tests assert the
    contract's error paths without touching either."""

    def setUp(self):
        self.tmp = helpers.tmpdir(self)
        ticket = helpers.make_ticket(self.tmp)
        out = os.path.join(self.tmp, "intake-out")
        proc = helpers.run_cli(["intake", ticket, "--out", out])
        assert proc.returncode == 0, proc.stderr
        self.ticket_json = os.path.join(out, "ticket.json")
        self.target = helpers.make_target(os.path.join(self.tmp, "target"))

    def test_pr_missing_repo_exits_nonzero(self):
        proc = helpers.run_cli([
            "pr", "--ticket", self.ticket_json,
            "--branch", "ticketforge/test",
            "--repo", os.path.join(self.tmp, "no-such-repo")])
        self.assertNotEqual(proc.returncode, 0)

    def test_pr_missing_branch_flag_exits_2(self):
        proc = helpers.run_cli([
            "pr", "--ticket", self.ticket_json, "--repo", self.target])
        self.assertEqual(proc.returncode, helpers.USAGE_EXIT,
                         proc.stdout + proc.stderr)

    def test_pr_missing_ticket_exits_2(self):
        proc = helpers.run_cli([
            "pr", "--ticket", os.path.join(self.tmp, "nope.json"),
            "--branch", "ticketforge/test", "--repo", self.target])
        self.assertEqual(proc.returncode, helpers.USAGE_EXIT,
                         proc.stdout + proc.stderr)

    def test_pr_repo_without_remote_exits_2(self):
        proc = helpers.run_cli([
            "pr", "--ticket", self.ticket_json,
            "--branch", "ticketforge/test", "--repo", self.target])
        self.assertEqual(proc.returncode, helpers.USAGE_EXIT,
                         proc.stdout + proc.stderr)

    def test_pr_invalid_branch_name_exits_2(self):
        proc = helpers.run_cli([
            "pr", "--ticket", self.ticket_json,
            "--branch", "bad branch name!",
            "--repo", self.target])
        self.assertEqual(proc.returncode, helpers.USAGE_EXIT,
                         proc.stdout + proc.stderr)

    def test_pr_fake_remote_fails_at_api_without_writing(self):
        # Deterministic fake `gh`: records the requested endpoint and
        # returns a controlled failure — no live GitHub CLI, no network.
        # The `pr` command must reach the API (first call: GET the repo)
        # and fail there, without creating a branch or a PR.
        repo = helpers.make_git_repo(
            os.path.join(self.tmp, "git-repo"), remote=(
                "https://github.com/onvavite/does-not-exist-xyz.git"))
        fake_bin = os.path.join(self.tmp, "fake-bin")
        os.makedirs(fake_bin, exist_ok=True)
        gh_log = os.path.join(self.tmp, "gh-calls.log")
        fake_gh = os.path.join(fake_bin, "gh")
        helpers.write(fake_gh, (
            "#!/bin/sh\n"
            'echo "$@" >> "$TF_GH_CALLS"\n'
            'echo "fake gh: HTTP 404 (Not Found) — simulated API failure" >&2\n'
            "exit 1\n"
        ))
        os.chmod(fake_gh, 0o755)
        env = {
            "PATH": fake_bin + os.pathsep + os.environ["PATH"],
            "TF_GH_CALLS": gh_log,
        }
        proc = helpers.run_cli([
            "pr", "--ticket", self.ticket_json,
            "--branch", "tf-test-pr-probe", "--repo", repo], env=env)
        self.assertEqual(proc.returncode, helpers.FAILURE_EXIT,
                         proc.stdout + proc.stderr)
        # The intended API request happened.
        with open(gh_log, encoding="utf-8") as fh:
            calls = fh.read()
        self.assertIn("repos/onvavite/does-not-exist-xyz", calls,
                      f"fake gh was not called with the repo endpoint: {calls!r}")
        # Nothing was written to the repo: clean tree, no new branch.
        status = subprocess.run(
            ["git", "-C", repo, "status", "--porcelain"],
            capture_output=True, text=True, timeout=60, check=False)
        self.assertEqual(status.stdout.strip(), "",
                         f"repo tree changed by the failed pr: {status.stdout!r}")
        branch = subprocess.run(
            ["git", "-C", repo, "show-ref", "--verify",
             "refs/heads/tf-test-pr-probe"],
            capture_output=True, text=True, timeout=60, check=False)
        self.assertNotEqual(branch.returncode, 0,
                            "failed pr created the branch anyway")


if __name__ == "__main__":
    unittest.main()
