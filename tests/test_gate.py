"""Tests for `ticketforge gate` — the quality gate.

Contract: `gate --review <review.json> --tests-pass <bool>
--coverage <float> [--out <gate-verdict.json>]` writes
`gate-verdict.json` `{"pass": <bool>, ...}` and exits 0 on pass,
3 on refusal. ``--out`` is a FILE path, not a directory.

Rules under test:
- every VALID High or Medium finding must be corrected (i.e. no valid
  High/Medium finding may remain in the review handed to the gate);
- tests must pass;
- coverage must be >= 0.80.

Also covered: `gate --run <run-id>` recomputes the verdict from
``evidence/runs/<run-id>/``.
"""

import json
import os
import shutil
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import helpers


def _run_gate(tmp, review_path, tests_pass="true", coverage="0.95"):
    out = os.path.join(tmp, "gate-out", "gate-verdict.json")
    proc = helpers.run_cli([
        "gate", "--review", review_path,
        "--tests-pass", tests_pass, "--coverage", coverage,
        "--out", out])
    return proc, out


def _review_with(tmp, findings):
    return helpers.make_review(tmp, findings)


class TestGatePass(unittest.TestCase):
    def setUp(self):
        self.tmp = helpers.tmpdir(self)

    def test_clean_review_passes(self):
        review = _review_with(self.tmp, [])
        proc, verdict = _run_gate(self.tmp, review)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        data = helpers.assert_json_file(self, verdict)
        self.assertTrue(data.get("pass") is True)

    def test_low_valid_finding_does_not_block(self):
        review = _review_with(self.tmp, [
            helpers.finding("Low", message="nitpick: rename variable")])
        proc, verdict = _run_gate(self.tmp, review)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertTrue(helpers.read_json(verdict).get("pass") is True)

    def test_invalid_high_finding_does_not_block(self):
        # valid=false means the finding was judged a false positive.
        review = _review_with(self.tmp, [
            helpers.finding("High", message="false alarm", valid=False)])
        proc, verdict = _run_gate(self.tmp, review)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertTrue(helpers.read_json(verdict).get("pass") is True)

    def test_coverage_exactly_080_passes(self):
        review = _review_with(self.tmp, [])
        proc, verdict = _run_gate(self.tmp, review, coverage="0.80")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertTrue(helpers.read_json(verdict).get("pass") is True)

    def test_verdict_file_has_pass_key(self):
        review = _review_with(self.tmp, [])
        proc, verdict = _run_gate(self.tmp, review)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        data = helpers.read_json(verdict)
        self.assertIn("pass", data)
        self.assertIsInstance(data["pass"], bool)
        self.assertIn("checks", data)
        self.assertIn("reason", data)

    def test_review_without_findings_key_passes(self):
        # Verified lenient behaviour: a review without a "findings" key
        # is treated as having no findings, so the gate passes.
        bare = helpers.write(
            os.path.join(self.tmp, "nofindings.json"), '{"foo": 1}')
        proc, verdict = _run_gate(self.tmp, bare)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertTrue(helpers.read_json(verdict).get("pass") is True)

    def test_coverage_above_one_passes(self):
        # Verified: no upper-bound check on coverage — 1.5 passes.
        review = _review_with(self.tmp, [])
        proc, verdict = _run_gate(self.tmp, review, coverage="1.5")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertTrue(helpers.read_json(verdict).get("pass") is True)


class TestGateRefuse(unittest.TestCase):
    def setUp(self):
        self.tmp = helpers.tmpdir(self)

    def test_valid_high_finding_refused_exit_3(self):
        review = _review_with(self.tmp, [
            helpers.finding("High", message="SQL injection")])
        proc, verdict = _run_gate(self.tmp, review)
        self.assertEqual(proc.returncode, helpers.GATE_EXIT,
                         proc.stdout + proc.stderr)
        self.assertTrue(helpers.read_json(verdict).get("pass") is False)

    def test_valid_medium_finding_refused_exit_3(self):
        review = _review_with(self.tmp, [
            helpers.finding("Medium", message="unchecked error path")])
        proc, verdict = _run_gate(self.tmp, review)
        self.assertEqual(proc.returncode, helpers.GATE_EXIT,
                         proc.stdout + proc.stderr)
        self.assertTrue(helpers.read_json(verdict).get("pass") is False)

    def test_tests_failing_refused_exit_3(self):
        review = _review_with(self.tmp, [])
        proc, verdict = _run_gate(self.tmp, review, tests_pass="false")
        self.assertEqual(proc.returncode, helpers.GATE_EXIT,
                         proc.stdout + proc.stderr)
        self.assertTrue(helpers.read_json(verdict).get("pass") is False)

    def test_coverage_below_threshold_refused(self):
        review = _review_with(self.tmp, [])
        proc, verdict = _run_gate(self.tmp, review, coverage="0.79")
        self.assertEqual(proc.returncode, helpers.GATE_EXIT,
                         proc.stdout + proc.stderr)
        self.assertTrue(helpers.read_json(verdict).get("pass") is False)

    def test_coverage_zero_refused(self):
        review = _review_with(self.tmp, [])
        proc, verdict = _run_gate(self.tmp, review, coverage="0.0")
        self.assertEqual(proc.returncode, helpers.GATE_EXIT,
                         proc.stdout + proc.stderr)
        self.assertTrue(helpers.read_json(verdict).get("pass") is False)

    def test_multiple_blockers_all_reported(self):
        review = _review_with(self.tmp, [
            helpers.finding("High", message="auth bypass"),
            helpers.finding("Medium", message="leaked stack trace")])
        proc, verdict = _run_gate(
            self.tmp, review, tests_pass="false", coverage="0.5")
        self.assertEqual(proc.returncode, helpers.GATE_EXIT,
                         proc.stdout + proc.stderr)
        data = helpers.read_json(verdict)
        self.assertTrue(data.get("pass") is False)
        blob = json.dumps(data).lower()
        self.assertTrue(
            "high" in blob or "finding" in blob or "reason" in blob,
            f"refusal verdict should explain why: {blob[:400]}")


class TestGateRunMode(unittest.TestCase):
    def setUp(self):
        self.tmp = helpers.tmpdir(self)

    def _evidence_run(self, tests_pass=True, coverage=0.92):
        run_dir = os.path.join(
            self.tmp, "evidence", "runs", "TF-X-1")
        review = helpers.make_review(self.tmp, [])
        os.makedirs(run_dir, exist_ok=True)
        shutil.copy(review, os.path.join(run_dir, "review.json"))
        helpers.write(os.path.join(run_dir, "run.json"), json.dumps({
            "run_id": "TF-X-1", "ticket": "TF-X", "branch": "tf-x",
            "stages": {}, "tests_pass": tests_pass, "coverage": coverage,
        }))
        return run_dir

    def test_gate_run_recomputes_from_evidence(self):
        self._evidence_run()
        out = os.path.join(self.tmp, "gv-run.json")
        proc = helpers.run_cli(
            ["gate", "--run", "TF-X-1", "--out", out],
            cwd=self.tmp, env={"PYTHONPATH": helpers.REPO_ROOT})
        self.assertEqual(proc.returncode, 0, proc.stderr)
        data = helpers.read_json(out)
        self.assertTrue(data.get("pass") is True)
        self.assertEqual(data.get("coverage"), 0.92)

    def test_gate_run_missing_run_exits_2(self):
        out = os.path.join(self.tmp, "gv-nope.json")
        proc = helpers.run_cli(
            ["gate", "--run", "NOPE", "--out", out],
            cwd=self.tmp, env={"PYTHONPATH": helpers.REPO_ROOT})
        self.assertEqual(proc.returncode, helpers.USAGE_EXIT,
                         proc.stdout + proc.stderr)

    def test_gate_pr_fake_remote_exits_2(self):
        # CI mode against a repo whose origin is a NON-EXISTENT GitHub
        # repo: the PR fetch fails and gate exits 2 (usage error).
        # GITHUB_REPOSITORY is blanked so the test is deterministic
        # in CI too (otherwise the CI repo would be used).
        repo = helpers.make_git_repo(
            os.path.join(self.tmp, "git-repo"), remote=(
                "https://github.com/onvavite/does-not-exist-xyz.git"))
        out = os.path.join(self.tmp, "gv-pr.json")
        proc = helpers.run_cli(
            ["gate", "--pr", "1", "--repo", repo, "--out", out],
            env={"PYTHONPATH": helpers.REPO_ROOT, "GITHUB_REPOSITORY": ""})
        self.assertEqual(proc.returncode, helpers.USAGE_EXIT,
                         proc.stdout + proc.stderr)


class TestGateErrors(unittest.TestCase):
    def setUp(self):
        self.tmp = helpers.tmpdir(self)

    def test_missing_review_file_exits_2(self):
        proc, _verdict = _run_gate(
            self.tmp, os.path.join(self.tmp, "nope.json"))
        self.assertEqual(proc.returncode, helpers.USAGE_EXIT,
                         proc.stdout + proc.stderr)

    def test_malformed_review_exits_2(self):
        bad = helpers.write(os.path.join(self.tmp, "bad.json"), "{oops")
        proc, _verdict = _run_gate(self.tmp, bad)
        self.assertEqual(proc.returncode, helpers.USAGE_EXIT,
                         proc.stdout + proc.stderr)

    def test_invalid_coverage_value_exits_2(self):
        review = _review_with(self.tmp, [])
        proc, _verdict = _run_gate(self.tmp, review, coverage="not-a-number")
        self.assertEqual(proc.returncode, helpers.USAGE_EXIT,
                         proc.stdout + proc.stderr)

    def test_missing_tests_pass_flag_exits_2(self):
        review = _review_with(self.tmp, [])
        proc = helpers.run_cli([
            "gate", "--review", review, "--coverage", "0.9",
            "--out", os.path.join(self.tmp, "o", "gate-verdict.json")])
        self.assertEqual(proc.returncode, helpers.USAGE_EXIT,
                         proc.stdout + proc.stderr)

    def test_no_verdict_file_on_invalid_input(self):
        bad = helpers.write(os.path.join(self.tmp, "bad.json"), "{oops")
        out = os.path.join(self.tmp, "gate-out", "gate-verdict.json")
        proc = helpers.run_cli([
            "gate", "--review", bad, "--tests-pass", "true",
            "--coverage", "0.9", "--out", out])
        self.assertNotEqual(proc.returncode, 0)
        self.assertFalse(os.path.isfile(out))


if __name__ == "__main__":
    unittest.main()
