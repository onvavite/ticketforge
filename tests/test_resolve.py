"""Tests for `ticketforge resolve` — the review resolver.

Contract: `resolve --review <review.json> --target <path>
--out <resolution.md>` fixes valid High/Medium findings in the target,
re-reviews, rewrites the review file in place, and exits 0 only when
no valid High/Medium finding remains (exit 1 otherwise). At most
3 attempts. ``--out`` is a FILE path, not a directory.

Fixes are message-driven (``ticketforge/resolve.py``): only findings
whose message says "hardcoded secret" or "unresolved marker" are
auto-fixable. Findings that the re-review no longer sees are dropped
— a stale finding (file absent from the code) resolves to exit 0.
"""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import helpers

TODO_TARGET = {
    "calc.py": (
        '"""Tiny calculator."""\n'
        "\n"
        "\n"
        "def add(a, b):\n"
        "    # TODO: remove this marker\n"
        "    return a + b\n"
    ),
    "tests/__init__.py": "",
}

SECRET_TARGET = {
    "calc.py": (
        '"""Tiny calculator."""\n'
        "\n"
        'api_key = "supersecret123"\n'
        "\n"
        "\n"
        "def add(a, b):\n"
        "    return a + b\n"
    ),
    "tests/__init__.py": "",
}

TODO_AND_SECRET_TARGET = {
    "calc.py": (
        '"""Tiny calculator."""\n'
        "\n"
        'api_key = "supersecret123"\n'
        "\n"
        "\n"
        "def add(a, b):\n"
        "    # TODO: remove this marker\n"
        "    return a + b\n"
    ),
    "tests/__init__.py": "",
}


def _run_resolve(tmp, review_path, target):
    out = os.path.join(tmp, "resolve-out", "resolution.md")
    proc = helpers.run_cli([
        "resolve", "--review", review_path, "--target", target, "--out", out])
    return proc, out


class TestResolveNominal(unittest.TestCase):
    def setUp(self):
        self.tmp = helpers.tmpdir(self)
        self.target = helpers.make_target(
            os.path.join(self.tmp, "target"), TODO_TARGET)

    def test_resolution_md_created(self):
        review = helpers.make_review(self.tmp, [
            helpers.finding("Medium", file="calc.py", line=5,
                            message="unresolved marker left in code: TODO")])
        proc, path = _run_resolve(self.tmp, review, self.target)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertTrue(os.path.isfile(path), "resolution.md missing")

    def test_resolution_addresses_each_finding(self):
        review = helpers.make_review(self.tmp, [
            helpers.finding("Medium", file="calc.py", line=5,
                            message="unresolved marker left in code: TODO")])
        proc, path = _run_resolve(self.tmp, review, self.target)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        with open(path) as fh:
            text = fh.read().lower()
        self.assertTrue("todo" in text or "calc.py" in text or "fixed" in text,
                        f"resolution.md does not mention the finding:\n{text[:500]}")

    def test_resolve_fixes_the_code(self):
        review = helpers.make_review(self.tmp, [
            helpers.finding("Medium", file="calc.py", line=5,
                            message="unresolved marker left in code: TODO")])
        proc, _path = _run_resolve(self.tmp, review, self.target)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        with open(os.path.join(self.target, "calc.py")) as fh:
            code = fh.read()
        self.assertNotIn("TODO", code,
                         "resolver claimed success but TODO is still in the code")

    def test_resolve_fixes_hardcoded_secret(self):
        target = helpers.make_target(
            os.path.join(self.tmp, "secret-target"), SECRET_TARGET)
        review = helpers.make_review(self.tmp, [
            helpers.finding("High", file="calc.py", line=3,
                            message="hardcoded secret assigned to 'api_key'")])
        proc, _path = _run_resolve(self.tmp, review, target)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        with open(os.path.join(target, "calc.py")) as fh:
            code = fh.read()
        self.assertNotIn("supersecret123", code,
                         "secret literal is still in the code after resolve")
        self.assertIn("os.environ.get", code)

    def test_resolve_iterates_when_re_review_surfaces_new_findings(self):
        # Input review lists ONLY the TODO; the secret is also in the
        # code, so the re-review after attempt 1 surfaces it and a
        # second attempt is needed.
        target = helpers.make_target(
            os.path.join(self.tmp, "both-target"), TODO_AND_SECRET_TARGET)
        review = helpers.make_review(self.tmp, [
            helpers.finding("Medium", file="calc.py", line=7,
                            message="unresolved marker left in code: TODO")])
        proc, path = _run_resolve(self.tmp, review, target)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        with open(path) as fh:
            text = fh.read()
        self.assertIn("Attempts used: 2 / 3", text)
        with open(os.path.join(target, "calc.py")) as fh:
            code = fh.read()
        self.assertNotIn("TODO", code)
        self.assertNotIn("supersecret123", code)

    def test_empty_findings_produces_resolution(self):
        review = helpers.make_review(self.tmp, [])
        proc, path = _run_resolve(self.tmp, review, self.target)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertTrue(os.path.isfile(path))
        with open(path) as fh:
            text = fh.read().lower()
        self.assertTrue("nothing" in text or "no finding" in text
                        or "0" in text or "none" in text,
                        f"empty-findings resolution should say so:\n{text[:300]}")

    def test_invalid_findings_are_not_fixed(self):
        review = helpers.make_review(self.tmp, [
            helpers.finding("High", file="calc.py", line=5,
                            message="false alarm", valid=False)])
        with open(os.path.join(self.target, "calc.py")) as fh:
            before = fh.read()
        proc, _path = _run_resolve(self.tmp, review, self.target)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        with open(os.path.join(self.target, "calc.py")) as fh:
            after = fh.read()
        self.assertEqual(before, after,
                         "invalid (false-positive) finding must not change code")


class TestResolveLimits(unittest.TestCase):
    def setUp(self):
        self.tmp = helpers.tmpdir(self)
        self.target = helpers.make_target(
            os.path.join(self.tmp, "target"), SECRET_TARGET)

    def test_unfixable_finding_stops_and_exits_1(self):
        # The finding points at line 1, but the secret is on line 3:
        # the fix attempt fails, the re-review still sees the secret,
        # and resolve stops (no infinite loop) with exit 1.
        review = helpers.make_review(self.tmp, [
            helpers.finding("High", file="calc.py", line=1,
                            message="hardcoded secret assigned to 'api_key'")])
        proc, path = _run_resolve(self.tmp, review, self.target)
        self.assertEqual(proc.returncode, helpers.FAILURE_EXIT,
                         proc.stdout + proc.stderr)
        with open(path) as fh:
            text = fh.read()
        self.assertIn("Attempts used: 1 / 3", text)
        self.assertIn("UNFIXABLE automatically", text)

    def test_resolve_never_exceeds_3_attempts(self):
        review = helpers.make_review(self.tmp, [
            helpers.finding("High", file="calc.py", line=1,
                            message="hardcoded secret assigned to 'api_key'")])
        proc, path = _run_resolve(self.tmp, review, self.target)
        self.assertEqual(proc.returncode, helpers.FAILURE_EXIT)
        with open(path) as fh:
            text = fh.read()
        attempts = int(text.split("Attempts used: ")[1].split(" /")[0])
        self.assertLessEqual(attempts, 3)

    def test_resolve_terminates_quickly(self):
        review = helpers.make_review(self.tmp, [
            helpers.finding("High", file="calc.py", line=1,
                            message="hardcoded secret assigned to 'api_key'")])
        # helpers.run_cli already enforces a timeout; reaching this line
        # proves termination. Just assert the call returned at all.
        proc, _path = _run_resolve(self.tmp, review, self.target)
        self.assertIsNotNone(proc.returncode)

    def test_finding_absent_from_code_is_dropped(self):
        # Quirk (verified): resolve trusts the re-review, so a finding
        # pointing at a file that does not exist in the target is
        # silently cleared — exit 0, "All ... resolved".
        # (Clean target: the re-review must find nothing at all.)
        target = helpers.make_target(os.path.join(self.tmp, "clean-target"))
        review = helpers.make_review(self.tmp, [
            helpers.finding("High", file="ghost.py", line=1,
                            message="unresolved marker left in code: TODO")])
        proc, path = _run_resolve(self.tmp, review, target)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        with open(path) as fh:
            text = fh.read()
        self.assertIn("All valid High/Medium findings resolved.", text)


class TestResolveErrors(unittest.TestCase):
    def setUp(self):
        self.tmp = helpers.tmpdir(self)
        self.target = helpers.make_target(os.path.join(self.tmp, "target"))

    def test_missing_review_exits_2(self):
        proc = helpers.run_cli([
            "resolve", "--review", os.path.join(self.tmp, "nope.json"),
            "--target", self.target,
            "--out", os.path.join(self.tmp, "o", "resolution.md")])
        self.assertEqual(proc.returncode, helpers.USAGE_EXIT,
                         proc.stdout + proc.stderr)

    def test_missing_target_exits_2(self):
        review = helpers.make_review(self.tmp, [])
        proc = helpers.run_cli([
            "resolve", "--review", review,
            "--target", os.path.join(self.tmp, "no-such-target"),
            "--out", os.path.join(self.tmp, "o", "resolution.md")])
        self.assertEqual(proc.returncode, helpers.USAGE_EXIT,
                         proc.stdout + proc.stderr)

    def test_malformed_review_exits_2(self):
        bad = helpers.write(os.path.join(self.tmp, "bad.json"), "nope")
        proc = helpers.run_cli([
            "resolve", "--review", bad, "--target", self.target,
            "--out", os.path.join(self.tmp, "o", "resolution.md")])
        self.assertEqual(proc.returncode, helpers.USAGE_EXIT,
                         proc.stdout + proc.stderr)


if __name__ == "__main__":
    unittest.main()
