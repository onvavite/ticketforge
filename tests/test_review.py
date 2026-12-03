"""Tests for `ticketforge review`.

Contract: `review --target <path> --ticket <ticket.json>
--out <review.json>` writes `review.json`:
    {"ticket": {...}, "target": ..., "findings": [
        {"severity": "High|Medium|Low", "file": ..., "line": ...,
         "message": ..., "valid": true|false}], "summary": {...}}
``--out`` is a FILE path, not a directory.

Real rules under test (``ticketforge/review.py``): hardcoded secret
-> High valid; an unresolved marker left in code -> Medium valid; style
issues (long line, tab, unused import, missing trailing newline) -> Low valid.
"""

import ast
import json
import os
import subprocess
import sys
import unittest
import unittest.mock
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import helpers

# The review is exercised in-process for the coverage plumbing (a subprocess
# cannot simulate a timed-out `trace` run).
if helpers.REPO_ROOT not in sys.path:
    sys.path.insert(0, helpers.REPO_ROOT)
from ticketforge import review as review_module


def _intake_ticket(tmp):
    ticket = helpers.make_ticket(tmp)
    out = os.path.join(tmp, "intake-out")
    proc = helpers.run_cli(["intake", ticket, "--out", out])
    assert proc.returncode == 0, proc.stderr
    return os.path.join(out, "ticket.json")


def _run_review(tmp, target, ticket_json):
    out = os.path.join(tmp, "review-out", "review.json")
    proc = helpers.run_cli([
        "review", "--target", target, "--ticket", ticket_json, "--out", out])
    return proc, out


def _git(repo, *args):
    proc = subprocess.run(["git", "-C", repo, *args],
                          capture_output=True, text=True, timeout=60,
                          check=False)
    assert proc.returncode == 0, f"git {args} failed: {proc.stderr}"
    return proc


def _commit(repo, message):
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", message)


class TestReviewNominal(unittest.TestCase):
    def setUp(self):
        self.tmp = helpers.tmpdir(self)
        self.ticket_json = _intake_ticket(self.tmp)
        self.target = helpers.make_target(os.path.join(self.tmp, "target"))

    def test_review_json_created(self):
        proc, path = _run_review(self.tmp, self.target, self.ticket_json)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertTrue(os.path.isfile(path), "review.json missing")

    def test_review_schema(self):
        proc, path = _run_review(self.tmp, self.target, self.ticket_json)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        data = helpers.assert_json_file(self, path)
        self.assertIn("findings", data)
        self.assertIsInstance(data["findings"], list)
        for item in data["findings"]:
            for key in ("severity", "file", "line", "message", "valid"):
                self.assertIn(key, item, f"finding missing {key!r}: {item!r}")
            self.assertIn(item["severity"], ("High", "Medium", "Low"))
            self.assertIsInstance(item["valid"], bool)
            self.assertIsInstance(item["line"], int)
            self.assertGreaterEqual(item["line"], 1)

    def test_review_embeds_ticket(self):
        proc, path = _run_review(self.tmp, self.target, self.ticket_json)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        data = helpers.read_json(path)
        self.assertEqual(data["ticket"]["id"], "TF-TEST-001")
        self.assertIn("summary", data)
        self.assertIn("open_valid_high_medium", data["summary"])

    def test_clean_target_has_no_high_findings(self):
        proc, path = _run_review(self.tmp, self.target, self.ticket_json)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        data = helpers.read_json(path)
        highs = [f for f in data["findings"]
                 if f["severity"] == "High" and f["valid"]]
        self.assertEqual(highs, [],
                         f"clean target flagged High: {highs!r}")

    def test_review_flags_todo_as_medium(self):
        bad = helpers.make_target(os.path.join(self.tmp, "bad-target"), {
            "calc.py": (
                '"""Tiny calculator."""\n'
                "\n"
                "def greet(name):\n"
                "    # TODO: fix this before merge\n"
                "    try:\n"
                "        return 'Hello, ' + name\n"
                "    except:\n"
                "        pass\n"
            ),
            "tests/__init__.py": "",
        })
        proc, path = _run_review(self.tmp, bad, self.ticket_json)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        data = helpers.read_json(path)
        todos = [f for f in data["findings"]
                 if "TODO" in f["message"] or "marker" in f["message"]]
        self.assertTrue(todos, "review missed the TODO marker: {}".format(
            json.dumps(data["findings"])[:600]))
        self.assertEqual(todos[0]["severity"], "Medium")
        self.assertTrue(todos[0]["valid"])

    def test_review_flags_hardcoded_secret_as_high(self):
        bad = helpers.make_target(os.path.join(self.tmp, "secret-target"), {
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
        })
        proc, path = _run_review(self.tmp, bad, self.ticket_json)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        data = helpers.read_json(path)
        secrets = [f for f in data["findings"]
                   if "secret" in f["message"]]
        self.assertTrue(secrets, "review missed the hardcoded secret: {}".format(
            json.dumps(data["findings"])[:600]))
        self.assertEqual(secrets[0]["severity"], "High")
        self.assertTrue(secrets[0]["valid"])
        self.assertEqual(secrets[0]["line"], 3)

    def test_finding_files_exist_in_target(self):
        proc, path = _run_review(self.tmp, self.target, self.ticket_json)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        data = helpers.read_json(path)
        for item in data["findings"]:
            if not item["file"]:
                continue
            full = os.path.join(self.target, item["file"])
            self.assertTrue(os.path.isfile(full),
                            "finding points at missing file {!r}".format(
                                item["file"]))

    def test_finding_lines_within_file(self):
        proc, path = _run_review(self.tmp, self.target, self.ticket_json)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        data = helpers.read_json(path)
        for item in data["findings"]:
            if not item["file"]:
                continue
            full = os.path.join(self.target, item["file"])
            if os.path.isfile(full):
                with open(full) as fh:
                    nlines = len(fh.readlines())
                self.assertLessEqual(item["line"], max(nlines, 1),
                                     "finding line {} beyond {} ({} lines)".format(
                                         item["line"], item["file"], nlines))


class TestReviewGitRepo(unittest.TestCase):
    """Review against a real git repo: changed files come from
    `git diff`, and modified lines uncovered by tests are flagged."""

    def setUp(self):
        self.tmp = helpers.tmpdir(self)
        self.ticket_json = _intake_ticket(self.tmp)
        self.repo = helpers.make_git_repo(os.path.join(self.tmp, "repo"))

    def test_review_clean_git_repo_reports_no_modified_lines(self):
        out = os.path.join(self.tmp, "review-out", "review.json")
        proc = helpers.run_cli([
            "review", "--target", self.repo, "--ticket", self.ticket_json,
            "--out", out])
        self.assertEqual(proc.returncode, 0, proc.stderr)
        data = helpers.read_json(out)
        self.assertTrue(
            any("no modified Python lines" in f["message"]
                for f in data["findings"]),
            "clean git repo should report unmeasurable coverage: {}".format(
                json.dumps(data["findings"])[:400]))

    def test_review_flags_uncovered_modified_lines(self):
        # Qodo PR#3 finding 2: `measure_coverage` must derive the uncovered
        # line numbers from the POSITION of each line in a stdlib `trace`
        # `.cover` file (the real format is `>>>>>> <source text>` with no
        # line number in it — the old parser tried to int() that text and
        # always failed, so `missed` was always empty and this finding
        # could never fire).
        # Append an untested function: its lines are modified (git diff)
        # but never executed by the test-suite -> Medium findings.
        with open(os.path.join(self.repo, "calc.py"), "a") as fh:
            fh.write("\n\ndef unused_helper(x):\n    return x * 2\n")
        out = os.path.join(self.tmp, "review-out", "review.json")
        proc = helpers.run_cli([
            "review", "--target", self.repo, "--ticket", self.ticket_json,
            "--out", out])
        self.assertEqual(proc.returncode, 0, proc.stderr)
        data = helpers.read_json(out)
        uncovered = [f for f in data["findings"]
                     if "not covered" in f["message"]]
        self.assertTrue(uncovered,
                        "review missed the uncovered modified lines: {}".format(
                            json.dumps(data["findings"])[:600]))
        self.assertEqual(uncovered[0]["severity"], "Medium")
        self.assertTrue(uncovered[0]["valid"])


class TestReviewDiffBase(unittest.TestCase):
    """`review --diff-base <sha>`: only what changed since the base is
    reviewed — the PR scope used by the gate workflow."""

    def setUp(self):
        self.tmp = helpers.tmpdir(self)
        self.ticket_json = _intake_ticket(self.tmp)
        self.repo = helpers.make_git_repo(os.path.join(self.tmp, "repo"))
        self.base_sha = _git(self.repo, "rev-parse", "HEAD").stdout.strip()

    def _review_diff_base(self, base_sha=None):
        out = os.path.join(self.tmp, "review-out", "review.json")
        proc = helpers.run_cli([
            "review", "--target", self.repo, "--ticket", self.ticket_json,
            "--diff-base", base_sha or self.base_sha, "--out", out])
        return proc, out

    def test_diff_base_flags_secret_added_after_base(self):
        with open(os.path.join(self.repo, "calc.py"), "a") as fh:
            fh.write('\napi_key = "supersecret123"\n')
        _commit(self.repo, "add secret")
        proc, path = self._review_diff_base()
        self.assertEqual(proc.returncode, 0, proc.stderr)
        data = helpers.read_json(path)
        secrets = [f for f in data["findings"]
                   if "secret" in f["message"] and f["file"] == "calc.py"]
        self.assertTrue(secrets, "diff-base review missed the added secret: {}".format(
            json.dumps(data["findings"])[:600]))
        self.assertEqual(secrets[0]["severity"], "High")
        self.assertTrue(secrets[0]["valid"])

    def test_diff_base_ignores_secret_on_unchanged_lines(self):
        # Secret present since the base commit, on a line the PR does not
        # touch: pre-existing debt must not block the PR.
        with open(os.path.join(self.repo, "calc.py"), "a") as fh:
            fh.write('\napi_key = "supersecret123"\n')
        _commit(self.repo, "add secret (base)")
        base_sha = _git(self.repo, "rev-parse", "HEAD").stdout.strip()
        with open(os.path.join(self.repo, "calc.py"), "a") as fh:
            fh.write("\n\ndef extra():\n    return 1\n")
        _commit(self.repo, "add clean helper")
        proc, path = self._review_diff_base(base_sha)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        data = helpers.read_json(path)
        secrets = [f for f in data["findings"] if "secret" in f["message"]]
        self.assertEqual(secrets, [],
                         f"pre-existing secret must not block the PR: {secrets!r}")

    def test_diff_base_flags_todo_added_after_base(self):
        with open(os.path.join(self.repo, "calc.py"), "a") as fh:
            fh.write("\n\n# TODO: remove this before merge\n")
        _commit(self.repo, "add todo")
        proc, path = self._review_diff_base()
        self.assertEqual(proc.returncode, 0, proc.stderr)
        data = helpers.read_json(path)
        todos = [f for f in data["findings"] if "marker" in f["message"]]
        self.assertTrue(todos, "diff-base review missed the added TODO: {}".format(
            json.dumps(data["findings"])[:600]))
        self.assertEqual(todos[0]["severity"], "Medium")
        self.assertTrue(todos[0]["valid"])

    def test_rename_only_pr_does_not_flag_old_debt_pr4_finding_6(self):
        # Qodo PR#3 finding 6: the debt is in the BASE commit, and the PR is
        # a pure rename — no line changes, so nothing may block it, and the
        # review must still say the coverage of changes is not measurable.
        with open(os.path.join(self.repo, "calc.py"), "a") as fh:
            fh.write("\n\n# TODO: debt that predates the rename\n")
        _commit(self.repo, "debt already in the base commit")
        base_sha = _git(self.repo, "rev-parse", "HEAD").stdout.strip()
        os.rename(os.path.join(self.repo, "calc.py"),
                  os.path.join(self.repo, "ledger.py"))
        _commit(self.repo, "rename calc.py -> ledger.py")
        proc, path = self._review_diff_base(base_sha)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        data = helpers.read_json(path)
        blockers = [f for f in data["findings"]
                    if f["valid"] and f["severity"] in ("High", "Medium")]
        self.assertEqual(blockers, [],
                         f"rename-only PR blocked by pre-existing debt: {blockers!r}")
        markers = [f for f in data["findings"]
                   if "no modified Python lines" in f["message"]]
        self.assertTrue(markers, json.dumps(data["findings"])[:400])
        self.assertFalse(markers[0]["valid"])

    def test_diff_base_unknown_base_exits_2(self):
        proc, _path = self._review_diff_base("0" * 40)
        self.assertEqual(proc.returncode, helpers.USAGE_EXIT,
                         proc.stdout + proc.stderr)


class TestReviewSecretSpansPr4(unittest.TestCase):
    """Qodo PR#3 finding 4: a secret finding must point at the VALUE, and
    survive the PR line filter when the secret sits on a continuation line.

    A finding carries the source span of the value (``line`` ..
    ``end_line``) and is kept when that span crosses a modified line.
    """

    def setUp(self):
        self.tmp = helpers.tmpdir(self)
        self.ticket_json = _intake_ticket(self.tmp)
        self.repo = helpers.make_git_repo(os.path.join(self.tmp, "repo"))
        self.base_sha = _git(self.repo, "rev-parse", "HEAD").stdout.strip()

    def _replace(self, new_calc, message="change calc.py"):
        """Write calc.py, commit it, and return the new commit sha."""
        with open(os.path.join(self.repo, "calc.py"), "w") as fh:
            fh.write(new_calc)
        _commit(self.repo, message)
        return _git(self.repo, "rev-parse", "HEAD").stdout.strip()

    def _review(self, base=None):
        out = os.path.join(self.tmp, "review-out", "review.json")
        proc = helpers.run_cli([
            "review", "--target", self.repo, "--ticket", self.ticket_json,
            "--diff-base", base or self.base_sha, "--out", out])
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return helpers.read_json(out)

    @staticmethod
    def _secrets(report, name="calc.py"):
        return [f for f in report["findings"]
                if "secret" in f["message"] and f["file"] == name]

    def _calc_line(self, needle):
        with open(os.path.join(self.repo, "calc.py")) as fh:
            return next(n for n, line in enumerate(fh.read().splitlines(), start=1)
                        if needle in line)

    def test_secret_added_in_multiline_call_flagged_pr4_finding_4(self):
        # A multi-line call in the base commit; the PR adds the keyword
        # argument on a continuation line, not on the opening line.
        self._replace(
            '"""Tiny calculator."""\n'
            "\n"
            "\n"
            "def add(a, b):\n"
            "    return a + b\n"
            "\n"
            "\n"
            "def connect():\n"
            "    client = make_client(\n"
            '        host="localhost",\n'
            '        api_key="supersecret123",\n'
            "        port=8080,\n"
            "    )\n"
            "    return client\n"
        )
        report = self._review()
        secrets = self._secrets(report)
        self.assertTrue(secrets, "review missed the secret in the multi-line "
                                 "call: {}".format(json.dumps(report["findings"])[:600]))
        found = secrets[0]
        self.assertEqual(found["severity"], "High")
        self.assertTrue(found["valid"])
        self.assertEqual(found["line"], self._calc_line("api_key"))
        self.assertEqual(found["end_line"], found["line"])
        self.assertIn("line", found)

    def test_secret_on_changed_continuation_line_flagged_pr4_finding_4(self):
        # A parenthesised assignment whose secret value lives on the line the
        # PR rewrites: the finding must survive the modified-line filter.
        base = self._replace(
            '"""Tiny calculator."""\n'
            "\n"
            "\n"
            "api_key = (\n"
            "    \"placeholder-value\"\n"
            ")\n"
            "\n"
            "\n"
            "def add(a, b):\n"
            "    return a + b\n"
        )
        with open(os.path.join(self.repo, "calc.py"), "w") as fh:
            fh.write(
                '"""Tiny calculator."""\n'
                "\n"
                "\n"
                "api_key = (\n"
                "    \"supersecret1234\"\n"
                ")\n"
                "\n"
                "\n"
                "def add(a, b):\n"
                "    return a + b\n"
            )
        _commit(self.repo, "real secret on the continuation line")
        report = self._review(base)
        secrets = self._secrets(report)
        self.assertTrue(secrets, "review missed the secret on the continuation "
                                 "line: {}".format(json.dumps(report["findings"])[:600]))
        self.assertEqual(secrets[0]["line"], self._calc_line("supersecret"))
        self.assertEqual(secrets[0]["severity"], "High")
        self.assertTrue(secrets[0]["valid"])

    def test_secret_spanning_several_lines_flagged_pr4_finding_4(self):
        # The value itself spans lines (implicit concatenation): the PR only
        # rewrites the last literal, and the span crossing it must be enough.
        base = self._replace(
            '"""Tiny calculator."""\n'
            "\n"
            "\n"
            "api_key = (\n"
            "    \"supersecret\"\n"
            "    \"placeholderpadding\"\n"
            ")\n"
            "\n"
            "\n"
            "def add(a, b):\n"
            "    return a + b\n"
        )
        with open(os.path.join(self.repo, "calc.py"), "w") as fh:
            fh.write(
                '"""Tiny calculator."""\n'
                "\n"
                "\n"
                "api_key = (\n"
                "    \"supersecret\"\n"
                "    \"1234567890abcd\"\n"
                ")\n"
                "\n"
                "\n"
                "def add(a, b):\n"
                "    return a + b\n"
            )
        _commit(self.repo, "rewrite the last literal only")
        report = self._review(base)
        secrets = self._secrets(report)
        self.assertTrue(secrets, "review missed the multi-line secret span: "
                                 "{}".format(json.dumps(report["findings"])[:600]))
        self.assertEqual(secrets[0]["severity"], "High")
        self.assertTrue(secrets[0]["valid"])
        # The span starts on the first literal and ends on the last: only the
        # last line is modified, the span still crosses it.
        self.assertLessEqual(secrets[0]["line"], self._calc_line("1234567890abcd"))
        self.assertGreaterEqual(secrets[0].get("end_line", secrets[0]["line"]),
                                self._calc_line("1234567890abcd"))


class TestReviewSecretDefaultsPr4(unittest.TestCase):
    """Qodo PR#3 finding 5: a secret hardcoded as a function parameter
    default is a real assignment path the AST scan used to skip."""

    def setUp(self):
        self.tmp = helpers.tmpdir(self)
        self.ticket_json = _intake_ticket(self.tmp)

    def _review(self, name):
        target = helpers.make_target(os.path.join(self.tmp, name), {
            "calc.py": (
                '"""Tiny calculator."""\n'
                "\n"
                "\n"
                "def connect(password=\"hunter2hunter2\"):\n"
                "    return password\n"
                "\n"
                "\n"
                "def connect_kw(*, api_key=\"sk-live-abcdef123456\"):\n"
                "    return api_key\n"
                "\n"
                "\n"
                "def connect_both(*args, retries=3, token=\"hunter2hunter2\"):\n"
                "    return retries, token\n"
                "\n"
                "\n"
                "async def connect_async(private_key=\"hunter2hunter2\"):\n"
                "    return private_key\n"
                "\n"
                "\n"
                "make = lambda api_key: api_key\n"
                "\n"
                "\n"
                "def add(a, b):\n"
                "    return a + b\n"
            ),
            "tests/__init__.py": "",
        })
        proc, path = _run_review(self.tmp, target, self.ticket_json)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return helpers.read_json(path)

    def test_secret_in_parameter_default_flagged_pr4_finding_5(self):
        data = self._review("defaults-target")
        secrets = [f for f in data["findings"] if "secret" in f["message"]]
        lines = {f["line"] for f in secrets}
        # positional default, keyword-only default, lambda/async defaults
        expected = {4, 8, 12, 16}
        self.assertTrue(expected <= lines,
                        f"missing default-secret findings: "
                        f"{json.dumps(data['findings'])[:800]}")
        for found in secrets:
            self.assertEqual(found["severity"], "High")
            self.assertTrue(found["valid"])
        # A non-secret parameter default must stay silent, and so must a
        # lambda parameter that has no default at all.
        self.assertNotIn(11, lines)   # retries=3
        self.assertNotIn(18, lines)   # make = lambda api_key: ...


class TestReviewConcatenatedSecretsPr4(unittest.TestCase):
    """Qodo PR#3 finding 8: `api_key = "supersecret" + "1234"` is a
    hardcoded secret, while a dynamic expression is not."""

    def setUp(self):
        self.tmp = helpers.tmpdir(self)
        self.ticket_json = _intake_ticket(self.tmp)

    def _review(self, api_key_line):
        target = helpers.make_target(os.path.join(self.tmp, "target"), {
            "calc.py": (
                '"""Tiny calculator."""\n'
                "\n"
                "\n"
                + api_key_line + "\n"
                "\n"
                "\n"
                "def add(a, b):\n"
                "    return a + b\n"
            ),
            "tests/__init__.py": "",
        })
        proc, path = _run_review(self.tmp, target, self.ticket_json)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        data = helpers.read_json(path)
        return [f for f in data["findings"] if "secret" in f["message"]]

    def test_concatenated_literal_secret_flagged_pr4_finding_8(self):
        secrets = self._review('api_key = "supersecret" + "1234"')
        self.assertTrue(secrets, "review missed the concatenated literal secret")
        self.assertEqual(secrets[0]["severity"], "High")
        self.assertTrue(secrets[0]["valid"])
        self.assertEqual(secrets[0]["line"], 4)

    def test_dynamic_expression_not_flagged_as_secret_pr4_finding_8(self):
        # Only part of the expression is static: not a hardcoded secret.
        secrets = self._review('api_key = "prefix-" + get_key()')
        self.assertEqual(secrets, [], f"dynamic expression flagged as a secret: {secrets!r}")

    def test_concatenation_in_multiline_call_flagged_pr4_finding_8(self):
        secrets = self._review(
            'connect(password="hunter2" + "-secret-value")')
        self.assertTrue(secrets, "review missed the concatenated keyword secret")
        self.assertEqual(secrets[0]["severity"], "High")
        self.assertEqual(secrets[0]["line"], 4)


class TestReviewCoverageJsonPr4(unittest.TestCase):
    """Qodo PR#3 finding 7: the review must consume the coverage.json the
    suite run already produced (instead of re-running everything under
    stdlib ``trace``), and never crash when that measurement times out."""

    def setUp(self):
        self.tmp = helpers.tmpdir(self)
        self.ticket = {"id": "TF-TEST-001", "title": "Add a helper",
                       "source": "ticket.json", "acceptance_criteria": ["x"]}
        self.repo = helpers.make_git_repo(os.path.join(self.tmp, "repo"))
        self.cov = os.path.join(self.tmp, "coverage.json")

    def _touch_calc(self):
        """A working-tree change to calc.py: the appended body never runs."""
        with open(os.path.join(self.repo, "calc.py"), "a") as fh:
            fh.write("\n\ndef unused(x):\n    return x * 2\n")

    def _uncovered_line(self):
        """The line the appended (never called) body ends on."""
        with open(os.path.join(self.repo, "calc.py")) as fh:
            return next(n for n, line in enumerate(fh.read().splitlines(), start=1)
                        if line.strip() == "return x * 2")

    def _forbid_trace(self):
        """Patch run_cmd so any `trace` invocation fails the test."""
        real = review_module.run_cmd

        def guard(argv, **kwargs):
            if "trace" in argv:
                raise AssertionError(
                    "the review must not re-run the suite under trace when "
                    "--coverage-json is given")
            return real(argv, **kwargs)

        return unittest.mock.patch.object(review_module, "run_cmd", guard)

    def _write_cov(self, files, totals=91.2):
        helpers.write(self.cov, json.dumps(
            {"totals": {"percent_covered": totals},
             "files": {name: {"missing_lines": lines} for name, lines in files.items()}}))
        return self.cov

    def test_review_survives_coverage_timeout_pr4_finding_7(self):
        # A timed-out measurement is reported, never raised: the review
        # finishes and the gate still gets a verdict.
        self._touch_calc()
        real = review_module.run_cmd

        def times_out_on_trace(argv, **kwargs):
            if "trace" in argv:
                raise subprocess.TimeoutExpired(cmd=argv, timeout=300)
            return real(argv, **kwargs)

        with unittest.mock.patch.object(review_module, "run_cmd", times_out_on_trace):
            report = review_module.review_target(Path(self.repo), self.ticket)
        notes = [f for f in report["findings"] if "coverage" in f["message"]]
        self.assertTrue(notes, "the timeout was not reported: "
                               f"{json.dumps(report['findings'])[:600]}")
        self.assertEqual(notes[0]["severity"], "Low")
        self.assertFalse(notes[0]["valid"])
        self.assertIn("timed out", notes[0]["message"])
        # Qodo PR#4 finding 8: the note already carries its own suffix, the
        # caller must not append it a second time.
        self.assertEqual(notes[0]["message"].count("not verified"), 1,
                         notes[0]["message"])
        self.assertNotIn("not covered", json.dumps(report["findings"]))

    def test_review_reads_coverage_json_pr4_finding_7(self):
        self._touch_calc()
        cover = self._write_cov({"calc.py": [self._uncovered_line()]})
        with self._forbid_trace():
            report = review_module.review_target(Path(self.repo), self.ticket,
                                                 coverage_json=cover)
        uncovered = [f for f in report["findings"] if "not covered" in f["message"]]
        self.assertEqual([f["line"] for f in uncovered], [self._uncovered_line()],
                         f"unexpected findings: {json.dumps(report['findings'])[:600]}")
        self.assertEqual(uncovered[0]["severity"], "Medium")
        self.assertTrue(uncovered[0]["valid"])
        self.assertEqual(uncovered[0]["file"], "calc.py")

    def test_review_reports_file_missing_from_coverage_json_pr4_finding_7(self):
        self._touch_calc()
        cover = self._write_cov({"other.py": [1]})  # calc.py is absent
        with self._forbid_trace():
            report = review_module.review_target(Path(self.repo), self.ticket,
                                                 coverage_json=cover)
        missing = [f for f in report["findings"]
                   if "no coverage data" in f["message"]]
        self.assertEqual([f["file"] for f in missing], ["calc.py"],
                         f"unexpected findings: {json.dumps(report['findings'])[:600]}")
        self.assertEqual(missing[0]["severity"], "Low")
        self.assertFalse(missing[0]["valid"])

    def test_review_missing_coverage_json_file_is_a_usage_error(self):
        with self.assertRaises(review_module.UsageError):
            review_module.review_target(Path(self.repo), self.ticket,
                                        coverage_json=os.path.join(self.tmp, "nope.json"))

    def test_cli_accepts_coverage_json_flag_pr4_finding_7(self):
        # End-to-end through the real CLI: `review --coverage-json <path>`.
        self._touch_calc()
        helpers.write(os.path.join(self.tmp, "ticket.json"),
                      json.dumps(self.ticket))
        cover = self._write_cov({"calc.py": [self._uncovered_line()]})
        out = os.path.join(self.tmp, "review-out", "review.json")
        proc = helpers.run_cli([
            "review", "--target", self.repo, "--ticket",
            os.path.join(self.tmp, "ticket.json"), "--out", out,
            "--coverage-json", cover])
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        data = helpers.read_json(out)
        self.assertEqual([f["line"] for f in data["findings"]
                          if "not covered" in f["message"]],
                         [self._uncovered_line()])


class TestReviewConfigFilesPr4(unittest.TestCase):
    """Qodo PR#3 finding 9: changed CI/config files must be examined — a PR
    that only touches a workflow cannot get an empty Python review."""

    WORKFLOW = (
        "name: tests\n"
        "on: [push]\n"
        "jobs:\n"
        "  tests:\n"
        "    runs-on: ubuntu-latest\n"
        "    steps:\n"
        "      - name: Run the test suite\n"
        "        run: python -m pytest tests/ -q\n"
        "      - name: Enforce the coverage floor\n"
        "        run: python -m coverage report --fail-under=80\n"
        "      - name: Run the factory gate\n"
        "        run: python -m ticketforge gate --review review.json\n"
    )

    def setUp(self):
        self.tmp = helpers.tmpdir(self)
        self.ticket_json = _intake_ticket(self.tmp)
        self.workflow = ".github/workflows/tests.yml"
        self.repo = helpers.make_git_repo(os.path.join(self.tmp, "repo"), {
            self.workflow: self.WORKFLOW,
            "calc.py": helpers.CALC_PY,
            "tests/__init__.py": "",
            "tests/test_calc.py": helpers.TEST_CALC_PY,
        })
        self.base_sha = _git(self.repo, "rev-parse", "HEAD").stdout.strip()

    def _change_workflow(self, text, message="change the workflow"):
        with open(os.path.join(self.repo, self.workflow), "w") as fh:
            fh.write(text)
        _commit(self.repo, message)

    def _review(self):
        out = os.path.join(self.tmp, "review-out", "review.json")
        proc = helpers.run_cli([
            "review", "--target", self.repo, "--ticket", self.ticket_json,
            "--diff-base", self.base_sha, "--out", out])
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return helpers.read_json(out)

    def test_gate_weakening_fail_under_flagged_medium_pr4_finding_9(self):
        self._change_workflow(self.WORKFLOW.replace("--fail-under=80",
                                                    "--fail-under=50"))
        data = self._review()
        weakened = [f for f in data["findings"]
                    if "fail-under" in f["message"] and f["severity"] == "Medium"]
        self.assertTrue(weakened,
                        f"weakened fail-under not flagged: {json.dumps(data['findings'])[:800]}")
        self.assertTrue(weakened[0]["valid"])
        self.assertEqual(weakened[0]["file"], self.workflow)
        self.assertIn(self.workflow, data.get("config_files", []))

    def test_continue_on_error_on_gate_step_flagged_medium_pr4_finding_9(self):
        self._change_workflow(
            self.WORKFLOW.replace(
                "        run: python -m ticketforge gate --review review.json\n",
                "        continue-on-error: true\n"
                "        run: python -m ticketforge gate --review review.json\n"))
        data = self._review()
        weakened = [f for f in data["findings"]
                    if "continue-on-error" in f["message"]
                    and f["severity"] == "Medium" and f["valid"]]
        self.assertTrue(weakened, f"continue-on-error not flagged: "
                                  f"{json.dumps(data['findings'])[:800]}")

    def test_removed_gate_invocation_flagged_medium_pr4_finding_9(self):
        self._change_workflow(
            self.WORKFLOW.replace(
                "      - name: Run the factory gate\n"
                "        run: python -m ticketforge gate --review review.json\n",
                ""))
        data = self._review()
        removed = [f for f in data["findings"]
                   if "ticketforge gate" in f["message"]
                   and f["severity"] == "Medium" and f["valid"]]
        self.assertTrue(removed, f"removed gate invocation not flagged: "
                                 f"{json.dumps(data['findings'])[:800]}")

    def test_cosmetic_workflow_change_is_low_only_pr4_finding_9(self):
        self._change_workflow(self.WORKFLOW.replace(
            "      - name: Run the factory gate\n",
            "      - name: Run the factory gate (audited)\n"))
        data = self._review()
        blockers = [f for f in data["findings"]
                    if f["valid"] and f["severity"] in ("High", "Medium")]
        self.assertEqual(blockers, [],
                         f"cosmetic workflow change must not block: {blockers!r}")
        marker = [f for f in data["findings"]
                  if "changed CI/config file" in f["message"]]
        self.assertTrue(marker, f"the config marker is missing: "
                                f"{json.dumps(data['findings'])[:600]}")
        self.assertEqual(marker[0]["severity"], "Low")
        self.assertFalse(marker[0]["valid"])
        self.assertIn(self.workflow, data.get("config_files", []))


class TestReviewDocstringMarkersPr4(unittest.TestCase):
    """Qodo PR#3 finding 10: an unresolved marker inside a docstring belongs
    to the code itself, so it is reported at the line it sits on."""

    def setUp(self):
        self.tmp = helpers.tmpdir(self)
        self.ticket_json = _intake_ticket(self.tmp)

    def _review(self, name, calc):
        target = helpers.make_target(os.path.join(self.tmp, name), {
            "calc.py": calc, "tests/__init__.py": ""})
        proc, path = _run_review(self.tmp, target, self.ticket_json)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return helpers.read_json(path)

    def test_marker_in_module_and_function_docstring_flagged_pr4_finding_10(self):
        data = self._review("docstring-target", (
            '"""Tiny calculator.\n'
            "\n"
            "FIXME: split the module once the flag lands\n"
            '"""\n'
            "\n"
            "\n"
            "def load(path):\n"
            '    """Read the file.\n'
            "\n"
            "    XXX: escalate on a missing path\n"
            '    """\n'
            "    return 1\n"
        ))
        markers = [f for f in data["findings"] if "marker" in f["message"]]
        self.assertEqual(sorted(f["line"] for f in markers), [3, 10],
                         f"markers must be reported on their own lines: "
                         f"{json.dumps(data['findings'])[:600]}")
        for found in markers:
            self.assertEqual(found["severity"], "Medium")
            self.assertTrue(found["valid"])
            self.assertEqual(found["file"], "calc.py")

    def test_marker_in_class_and_method_docstring_flagged_pr4_finding_10(self):
        data = self._review("class-docstring-target", (
            '"""Module."""\n'
            "\n"
            "\n"
            "class Ledger:\n"
            '    """Ledger base.\n'
            "\n"
            "    HACK: move the totals out\n"
            '    """\n'
            "\n"
            "    def totals(self):\n"
            '        """Totals.\n'
            "\n"
            "        TODO: cache the total\n"
            '        """\n'
            "        return 0\n"
        ))
        markers = [f for f in data["findings"] if "marker" in f["message"]]
        self.assertEqual(sorted(f["line"] for f in markers), [7, 13],
                         f"class/method markers must be reported: "
                         f"{json.dumps(data['findings'])[:600]}")

    def test_plain_string_literal_marker_still_ignored_pr4_finding_10(self):
        # A marker inside a plain string (a fixture, a message) is not a
        # marker left in the code: the docstring scan must not see it.
        data = self._review("literal-target", (
            '"""Tiny calculator."""\n'
            "\n"
            "\n"
            "NOTE = \"# TODO: remove this marker\"\n"
            "\n"
            "\n"
            "def add(a, b):\n"
            "    return a + b\n"
        ))
        markers = [f for f in data["findings"] if "marker" in f["message"]]
        self.assertEqual(markers, [], f"string literal flagged: {markers!r}")


class TestReviewGateRefusalPr4Followup(unittest.TestCase):
    """Qodo PR#3 follow-up: the CI gate refused PR #4 because 15 lines this
    very PR changed were never executed by the test-suite.

    Each test below runs one of those lines for real, so the gate's own
    "modified line not covered" rule stops firing on them. Production code
    is untouched: these are tests only, and the fixtures stay string
    literals so the reviewer never sees a secret-looking assignment in a
    test file.
    """

    def setUp(self):
        self.tmp = helpers.tmpdir(self)
        self.ticket = {"id": "TF-TEST-001", "title": "Add a helper",
                       "source": "ticket.json", "acceptance_criteria": ["x"]}

    @staticmethod
    def _secrets(report):
        return [f for f in report["findings"] if "secret" in f["message"]]

    def _review_target(self, name, calc):
        """Review a non-git flat target built from the given calc source."""
        target = helpers.make_target(os.path.join(self.tmp, name), {
            "calc.py": calc, "tests/__init__.py": ""})
        return review_module.review_target(Path(target), self.ticket)

    # Qodo PR#3 follow-up: gate flagged line 88 as uncovered — the branch
    # taken when neither the HEAD diff nor the status listing can be read.
    def test_changed_paths_empty_when_no_diff_and_no_status_pr4_followup(self):
        def both_fail(argv, **kwargs):
            return subprocess.CompletedProcess(argv, 1, stdout="", stderr="no git")

        with unittest.mock.patch.object(review_module, "run_cmd", both_fail):
            paths, from_status = review_module._changed_paths(Path(self.tmp))
        self.assertEqual(paths, [])
        self.assertTrue(from_status)

    # Qodo PR#3 follow-up: gate flagged lines 89-90 as uncovered — the
    # porcelain parsing used when there is no HEAD to diff against. A
    # repository that has never been committed is exactly that case, and it
    # is driven through real git so the format is the real one.
    def test_changed_paths_parses_porcelain_without_a_head_pr4_followup(self):
        repo = os.path.join(self.tmp, "fresh")
        os.makedirs(repo)
        _git(repo, "init", "-q")
        with open(os.path.join(repo, "calc.py"), "w", encoding="utf-8") as fh:
            fh.write("def add(a, b):\n    return a + b\n")
        paths, from_status = review_module._changed_paths(Path(repo))
        self.assertEqual(paths, ["calc.py"])
        self.assertTrue(from_status)

    # Qodo PR#3 follow-up: gate flagged lines 132-133 as uncovered — the
    # guard for a changed config path that cannot be read any more.
    def test_config_findings_skip_unreadable_path_pr4_followup(self):
        gone = Path(self.tmp) / "gone" / "pipeline.yml"
        self.assertEqual(
            review_module._config_findings(Path(self.tmp), [gone], None), [])

    # Qodo PR#3 follow-up: gate flagged line 239 as uncovered — the guard
    # for a coverage report whose files block is not an object at all.
    def test_missing_lines_ignores_a_files_block_that_is_not_an_object_pr4_followup(self):
        report = helpers.write(os.path.join(self.tmp, "cov.json"), '{"files": []}')
        self.assertEqual(
            review_module._missing_lines_from_coverage_json(Path(report)), ({}, None))

    # Qodo PR#3 follow-up: gate flagged line 244 as uncovered — the guard
    # that skips a file entry carrying no missing lines at all, while a
    # sibling entry with some is still indexed.
    # Qodo PR#4 finding 7: an empty `missing_lines` list is DATA (the file is
    # fully covered), not an absent one — it is now indexed with an empty
    # set, so a fully covered file is never reported as unmeasured.
    def test_missing_lines_indexes_fully_covered_files_pr5_finding_7(self):
        report = helpers.write(
            os.path.join(self.tmp, "cov.json"),
            '{"files": {"a.py": {"missing_lines": []}, '
            '"b.py": {"missing_lines": [7]}, "c.py": {}}}')
        self.assertEqual(
            review_module._missing_lines_from_coverage_json(Path(report)),
            ({"a.py": set(), "b.py": {7}}, None))

    # Qodo PR#3 follow-up: gate flagged line 267 as uncovered — the suffix
    # match that resolves a file recorded under a path relative to another
    # directory than the review target.
    def test_lookup_missing_lines_matches_a_path_suffix_pr4_followup(self):
        self.assertEqual(
            review_module._lookup_missing_lines({"some/dir/calc.py": {13}}, "calc.py"),
            {13})

    # Qodo PR#3 follow-up: gate flagged line 280 as uncovered — the guard
    # for a target that has no test directory to measure at all.
    def test_measured_missing_lines_without_a_tests_dir_pr4_followup(self):
        plain = os.path.join(self.tmp, "no-tests")
        os.makedirs(plain)
        self.assertEqual(
            review_module._measured_missing_lines(Path(plain)), (0.0, {}, None))

    # Qodo PR#3 follow-up: gate flagged line 300 as uncovered — the guard
    # for a test run that exits non-zero. run_cmd is patched so the real
    # suite is never started; only the outcome is simulated.
    def test_measured_missing_lines_when_the_test_run_fails_pr4_followup(self):
        target = helpers.make_target(os.path.join(self.tmp, "target"))

        def failing(argv, **kwargs):
            return subprocess.CompletedProcess(argv, 1, stdout="", stderr="boom")

        with unittest.mock.patch.object(review_module, "run_cmd", failing):
            self.assertEqual(
                review_module._measured_missing_lines(Path(target)), (0.0, {}, None))

    # Qodo PR#3 follow-up: gate flagged line 348 as uncovered — the guard
    # for a value node that carries no end line: the finding stays a
    # single-line finding instead of widening onto whatever follows.
    def test_secret_finding_single_line_when_node_has_no_end_line_pr4_followup(self):
        node = ast.Constant(value="supersecret123", lineno=5)
        self.assertIsNone(node.end_lineno)
        found = review_module._secret_value_finding(node, "api_key", "calc.py")
        self.assertIsNotNone(found)
        self.assertEqual((found["line"], found["end_line"]), (5, 5))

    # Qodo PR#3 follow-up: gate flagged line 381 as uncovered — the
    # conditional-expression branch: a secret picked by a conditional is
    # still hardcoded in the source.
    def test_secret_in_conditional_expression_flagged_pr4_followup(self):
        data = self._review_target("ifexp-target", (
            '"""Tiny calculator."""\n'
            "\n"
            "\n"
            'api_key = "supersecret123" if debug else "othersecret456"\n'
            "\n"
            "\n"
            "def add(a, b):\n"
            "    return a + b\n"
        ))
        secrets = self._secrets(data)
        self.assertTrue(secrets, "conditional secret missed: "
                                 f"{json.dumps(data['findings'])[:600]}")
        self.assertEqual(secrets[0]["severity"], "High")
        self.assertTrue(secrets[0]["valid"])
        self.assertEqual(secrets[0]["line"], 4)

    # Qodo PR#3 follow-up: gate flagged line 455 as uncovered — the
    # annotated-assignment branch: a name bound with a type annotation is
    # an assignment like any other, while the bare annotation binds nothing.
    def test_secret_in_annotated_assignment_flagged_pr4_followup(self):
        data = self._review_target("annassign-target", (
            '"""Tiny calculator."""\n'
            "\n"
            "\n"
            'api_key: str = "supersecret123"\n'
            "\n"
            "api_key: str\n"
            "\n"
            "\n"
            "def add(a, b):\n"
            "    return a + b\n"
        ))
        secrets = self._secrets(data)
        self.assertEqual({f["line"] for f in secrets}, {4},
                         f"annotated secret misreported: {secrets!r}")
        self.assertEqual(secrets[0]["severity"], "High")
        self.assertTrue(secrets[0]["valid"])


class TestReviewPrecision(unittest.TestCase):
    """The reviewer flags real code, not fixture text inside strings."""

    def setUp(self):
        self.tmp = helpers.tmpdir(self)
        self.ticket_json = _intake_ticket(self.tmp)

    def test_secret_text_inside_string_literal_not_flagged(self):
        target = helpers.make_target(os.path.join(self.tmp, "target"), {
            "calc.py": (
                '"""Tiny calculator."""\n'
                "\n"
                'NOTE = "api_key = \'supersecret123\'"\n'
                "\n"
                "\n"
                "def add(a, b):\n"
                "    return a + b\n"
            ),
            "tests/__init__.py": "",
        })
        proc, path = _run_review(self.tmp, target, self.ticket_json)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        data = helpers.read_json(path)
        secrets = [f for f in data["findings"] if "secret" in f["message"]]
        self.assertEqual(secrets, [],
                         f"string-literal text must not be flagged: {secrets!r}")

    def test_todo_text_inside_string_literal_not_flagged(self):
        target = helpers.make_target(os.path.join(self.tmp, "target"), {
            "calc.py": (
                '"""Tiny calculator."""\n'
                "\n"
                'NOTE = "# TODO: remove this marker"\n'
                "\n"
                "\n"
                "def add(a, b):\n"
                "    return a + b\n"
            ),
            "tests/__init__.py": "",
        })
        proc, path = _run_review(self.tmp, target, self.ticket_json)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        data = helpers.read_json(path)
        todos = [f for f in data["findings"] if "marker" in f["message"]]
        self.assertEqual(todos, [],
                         f"string-literal text must not be flagged: {todos!r}")


class TestReviewErrors(unittest.TestCase):
    def setUp(self):
        self.tmp = helpers.tmpdir(self)
        self.ticket_json = _intake_ticket(self.tmp)
        self.target = helpers.make_target(os.path.join(self.tmp, "target"))

    def test_missing_target_exits_2(self):
        proc = helpers.run_cli([
            "review", "--target", os.path.join(self.tmp, "no-such-target"),
            "--ticket", self.ticket_json,
            "--out", os.path.join(self.tmp, "o", "review.json")])
        self.assertEqual(proc.returncode, helpers.USAGE_EXIT,
                         proc.stdout + proc.stderr)

    def test_missing_ticket_exits_2(self):
        proc = helpers.run_cli([
            "review", "--target", self.target,
            "--ticket", os.path.join(self.tmp, "nope.json"),
            "--out", os.path.join(self.tmp, "o", "review.json")])
        self.assertEqual(proc.returncode, helpers.USAGE_EXIT,
                         proc.stdout + proc.stderr)

    def test_malformed_ticket_exits_2(self):
        bad = helpers.write(os.path.join(self.tmp, "bad.json"), "[1,2")
        proc = helpers.run_cli([
            "review", "--target", self.target, "--ticket", bad,
            "--out", os.path.join(self.tmp, "o", "review.json")])
        self.assertEqual(proc.returncode, helpers.USAGE_EXIT,
                         proc.stdout + proc.stderr)

    def test_missing_ticket_flag_exits_2(self):
        proc = helpers.run_cli([
            "review", "--target", self.target,
            "--out", os.path.join(self.tmp, "o", "review.json")])
        self.assertEqual(proc.returncode, helpers.USAGE_EXIT,
                         proc.stdout + proc.stderr)


class TestReviewWorkflowStepsPr5(unittest.TestCase):
    """Qodo PR#4 findings 5 and 1: a `continue-on-error` setting belongs to
    its own workflow step, and a commented-out command is not an invocation.

    Only the step that actually runs the gate can weaken it, and a command
    that a YAML comment or a commented shell command disables no longer
    runs — so it counts as removed, not as live.
    """

    WORKFLOW = (
        "name: gate\n"
        "on: [pull_request]\n"
        "jobs:\n"
        "  gate:\n"
        "    runs-on: ubuntu-latest\n"
        "    steps:\n"
        "      - name: Run the test suite\n"
        "        run: python -m pytest tests/ -q\n"
        "      - name: Demo-app smoke check (informational only)\n"
        "        run: python -m ticketforge review --target examples/demo-app\n"
        "      - name: Enforce the coverage floor\n"
        "        run: python -m coverage report --fail-under=80\n"
        "      - name: Run the factory gate\n"
        "        run: python -m ticketforge gate --review review.json\n"
    )

    GATE_STEP = (
        "      - name: Run the factory gate\n"
        "        run: python -m ticketforge gate --review review.json\n"
    )
    SMOKE_STEP = (
        "      - name: Demo-app smoke check (informational only)\n"
        "        run: python -m ticketforge review --target examples/demo-app\n"
    )

    def setUp(self):
        self.tmp = helpers.tmpdir(self)
        self.ticket_json = _intake_ticket(self.tmp)
        self.workflow = ".github/workflows/gate.yml"
        self.repo = helpers.make_git_repo(os.path.join(self.tmp, "repo"), {
            self.workflow: self.WORKFLOW,
            "calc.py": helpers.CALC_PY,
            "tests/__init__.py": "",
            "tests/test_calc.py": helpers.TEST_CALC_PY,
        })
        self.base_sha = _git(self.repo, "rev-parse", "HEAD").stdout.strip()

    def _change_workflow(self, text, message="change the workflow"):
        with open(os.path.join(self.repo, self.workflow), "w") as fh:
            fh.write(text)
        _commit(self.repo, message)

    def _review(self):
        out = os.path.join(self.tmp, "review-out", "review.json")
        proc = helpers.run_cli([
            "review", "--target", self.repo, "--ticket", self.ticket_json,
            "--diff-base", self.base_sha, "--out", out])
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return helpers.read_json(out)

    def test_continue_on_error_on_an_informational_step_is_not_flagged_pr5_finding_5(self):
        self._change_workflow(self.WORKFLOW.replace(
            "        run: python -m ticketforge review --target examples/demo-app\n",
            "        continue-on-error: true\n"
            "        run: python -m ticketforge review --target examples/demo-app\n"))
        data = self._review()
        blockers = [f for f in data["findings"]
                    if f["valid"] and f["severity"] in ("High", "Medium")]
        self.assertEqual(blockers, [],
                         f"an informational step must not block the PR: {blockers!r}")
        marker = [f for f in data["findings"]
                  if "changed CI/config file" in f["message"]]
        self.assertTrue(marker, f"the Low marker is missing: "
                                f"{json.dumps(data['findings'])[:600]}")

    def test_continue_on_error_on_the_gate_step_is_flagged_pr5_finding_5(self):
        self._change_workflow(self.WORKFLOW.replace(
            "        run: python -m ticketforge gate --review review.json\n",
            "        continue-on-error: true\n"
            "        run: python -m ticketforge gate --review review.json\n"))
        data = self._review()
        weakened = [f for f in data["findings"]
                    if "continue-on-error" in f["message"]
                    and f["severity"] == "Medium" and f["valid"]]
        self.assertTrue(weakened, f"the gate step was let off the leash: "
                                  f"{json.dumps(data['findings'])[:800]}")

    def test_commented_out_gate_command_flagged_medium_pr5_finding_1(self):
        self._change_workflow(self.WORKFLOW.replace(
            "        run: python -m ticketforge gate --review review.json\n",
            "        # run: python -m ticketforge gate --review review.json\n"))
        data = self._review()
        removed = [f for f in data["findings"]
                   if "ticketforge gate" in f["message"]
                   and f["severity"] == "Medium" and f["valid"]]
        self.assertTrue(removed, f"commented-out gate command not flagged: "
                                 f"{json.dumps(data['findings'])[:800]}")

    def test_commented_shell_gate_command_flagged_medium_pr5_finding_1(self):
        # Inside a `run: |` block the comment is a shell one: the command
        # is still textually present, it just never runs any more.
        self._change_workflow(self.WORKFLOW.replace(
            "        run: python -m ticketforge gate --review review.json\n",
            "        run: |\n"
            "          # python -m ticketforge gate --review review.json\n"))
        data = self._review()
        removed = [f for f in data["findings"]
                   if "ticketforge gate" in f["message"]
                   and f["severity"] == "Medium" and f["valid"]]
        self.assertTrue(removed, f"commented shell command not flagged: "
                                 f"{json.dumps(data['findings'])[:800]}")

    def test_the_first_step_of_the_block_is_examined_pr5_finding_5(self):
        # A real steps block starts with `- uses: actions/checkout@v4`, and
        # the gate is often the very first named step: dropping the first
        # item of the block would hide both of these findings.
        first_step_workflow = (
            "name: gate\n"
            "on: [pull_request]\n"
            "jobs:\n"
            "  gate:\n"
            "    runs-on: ubuntu-latest\n"
            "    steps:\n"
            "      - uses: actions/checkout@v4\n"
            "      - name: Run the factory gate\n"
            "        run: python -m ticketforge gate --review review.json\n"
            "      - name: Enforce the coverage floor\n"
            "        run: python -m coverage report --fail-under=80\n"
        )
        self._change_workflow(first_step_workflow)
        data = self._review()
        removed = [f for f in data["findings"]
                   if "ticketforge gate" in f["message"]
                   and f["severity"] == "Medium" and f["valid"]]
        self.assertEqual(removed, [],
                         "the first step still runs the gate: "
                         f"{json.dumps(data['findings'])[:600]}")

    def test_continue_on_error_on_the_first_gate_step_is_flagged_pr5_finding_5(self):
        first_step_workflow = (
            "name: gate\n"
            "on: [pull_request]\n"
            "jobs:\n"
            "  gate:\n"
            "    runs-on: ubuntu-latest\n"
            "    steps:\n"
            "      - name: Run the factory gate\n"
            "        run: python -m ticketforge gate --review review.json\n"
            "      - name: Enforce the coverage floor\n"
            "        run: python -m coverage report --fail-under=80\n"
        )
        self._change_workflow(first_step_workflow.replace(
            "        run: python -m ticketforge gate --review review.json\n",
            "        continue-on-error: true\n"
            "        run: python -m ticketforge gate --review review.json\n"))
        data = self._review()
        weakened = [f for f in data["findings"]
                    if "continue-on-error" in f["message"]
                    and f["severity"] == "Medium" and f["valid"]]
        self.assertTrue(weakened, f"the first gate step was let off the leash: "
                                  f"{json.dumps(data['findings'])[:800]}")

    def test_commented_first_gate_step_still_flagged_pr5_finding_1(self):
        first_step_workflow = (
            "name: gate\n"
            "on: [pull_request]\n"
            "jobs:\n"
            "  gate:\n"
            "    runs-on: ubuntu-latest\n"
            "    steps:\n"
            "      - name: Run the factory gate\n"
            "        run: python -m ticketforge gate --review review.json\n"
            "      - name: Enforce the coverage floor\n"
            "        run: python -m coverage report --fail-under=80\n"
        )
        self._change_workflow(first_step_workflow.replace(
            "        run: python -m ticketforge gate --review review.json\n",
            "        # run: python -m ticketforge gate --review review.json\n"))
        data = self._review()
        removed = [f for f in data["findings"]
                   if "ticketforge gate" in f["message"]
                   and f["severity"] == "Medium" and f["valid"]]
        self.assertTrue(removed, f"commented-out first gate step not flagged: "
                                 f"{json.dumps(data['findings'])[:800]}")

    def test_commented_gate_step_is_not_let_off_the_leash_pr5_finding_5(self):
        # The gate command is commented out, so the step no longer runs the
        # gate: its continue-on-error is inert, and the lost invocation is
        # what gets reported instead.
        self._change_workflow(self.WORKFLOW.replace(
            "        run: python -m ticketforge gate --review review.json\n",
            "        continue-on-error: true\n"
            "        # run: python -m ticketforge gate --review review.json\n"))
        data = self._review()
        self.assertEqual(
            [f for f in data["findings"]
             if "continue-on-error" in f["message"]], [])
        removed = [f for f in data["findings"]
                   if "ticketforge gate" in f["message"]
                   and f["severity"] == "Medium" and f["valid"]]
        self.assertTrue(removed, f"lost gate invocation not flagged: "
                                 f"{json.dumps(data['findings'])[:800]}")


class TestReviewDeletedWorkflowPr5(unittest.TestCase):
    """Qodo PR#4 finding 6: deleting a workflow, or emptying it of the gate,
    must be reported instead of silently skipped."""

    WORKFLOW = TestReviewWorkflowStepsPr5.WORKFLOW

    def setUp(self):
        self.tmp = helpers.tmpdir(self)
        self.ticket_json = _intake_ticket(self.tmp)
        self.workflow = ".github/workflows/gate.yml"
        self.repo = helpers.make_git_repo(os.path.join(self.tmp, "repo"), {
            self.workflow: self.WORKFLOW,
            "calc.py": helpers.CALC_PY,
            "tests/__init__.py": "",
            "tests/test_calc.py": helpers.TEST_CALC_PY,
        })
        self.base_sha = _git(self.repo, "rev-parse", "HEAD").stdout.strip()

    def _review(self):
        out = os.path.join(self.tmp, "review-out", "review.json")
        proc = helpers.run_cli([
            "review", "--target", self.repo, "--ticket", self.ticket_json,
            "--diff-base", self.base_sha, "--out", out])
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return helpers.read_json(out)

    def test_deleted_workflow_flagged_medium_pr5_finding_6(self):
        os.remove(os.path.join(self.repo, self.workflow))
        _commit(self.repo, "delete the gate workflow")
        data = self._review()
        deleted = [f for f in data["findings"]
                   if "deleted" in f["message"]
                   and f["severity"] == "Medium" and f["valid"]]
        self.assertTrue(deleted, f"deleted workflow not flagged: "
                                 f"{json.dumps(data['findings'])[:800]}")
        marker = [f for f in data["findings"]
                  if "changed CI/config file" in f["message"]]
        self.assertTrue(marker, f"the Low manual-review marker is missing: "
                                f"{json.dumps(data['findings'])[:600]}")
        self.assertFalse(marker[0]["valid"])
        self.assertIn(self.workflow, data.get("config_files", []))

    def test_emptied_workflow_flagged_medium_pr5_finding_6(self):
        # The file survives, its content does not: the gate is gone just the
        # same, and an empty file must not be mistaken for "nothing to say".
        with open(os.path.join(self.repo, self.workflow), "w") as fh:
            fh.write("")
        _commit(self.repo, "empty the gate workflow")
        data = self._review()
        deleted = [f for f in data["findings"]
                   if "deleted" in f["message"]
                   and f["severity"] == "Medium" and f["valid"]]
        self.assertTrue(deleted, f"emptied workflow not flagged: "
                                 f"{json.dumps(data['findings'])[:800]}")

    def test_removed_fail_under_flagged_medium_pr5_finding_6(self):
        with open(os.path.join(self.repo, self.workflow), "w") as fh:
            fh.write(self.WORKFLOW.replace(
                "        run: python -m coverage report --fail-under=80\n",
                "        run: python -m coverage report\n"))
        _commit(self.repo, "drop the coverage floor")
        data = self._review()
        weakened = [f for f in data["findings"]
                    if "fail-under" in f["message"]
                    and f["severity"] == "Medium" and f["valid"]]
        self.assertTrue(weakened, f"removed fail-under not flagged: "
                                  f"{json.dumps(data['findings'])[:800]}")

    def test_commented_out_fail_under_flagged_medium_pr5_finding_6(self):
            # The flag is still written, but a comment disables it: the floor is
            # gone, and the workflow is reported for it.
            with open(os.path.join(self.repo, self.workflow), "w") as fh:
                fh.write(self.WORKFLOW.replace(
                    "        run: python -m coverage report --fail-under=80\n",
                    "        run: |\n"
                    "          # python -m coverage report --fail-under=80\n"))
            _commit(self.repo, "comment out the coverage floor")
            data = self._review()
            weakened = [f for f in data["findings"]
                        if "fail-under" in f["message"]
                        and f["severity"] == "Medium" and f["valid"]]
            self.assertTrue(weakened, f"commented-out floor not flagged: "
                                      f"{json.dumps(data['findings'])[:800]}")

    def test_lowered_fail_under_still_flagged_once_pr5_finding_6(self):
            with open(os.path.join(self.repo, self.workflow), "w") as fh:
                fh.write(self.WORKFLOW.replace("--fail-under=80", "--fail-under=50"))
            _commit(self.repo, "lower the coverage floor")
            data = self._review()
            weakened = [f for f in data["findings"]
                        if "fail-under" in f["message"]
                        and f["severity"] == "Medium" and f["valid"]]
            self.assertEqual(len(weakened), 1,
                             f"one weakening must be reported once: "
                             f"{json.dumps(weakened)[:400]}")
            self.assertIn("50", weakened[0]["message"])

    def test_deleted_non_workflow_config_gets_the_marker_only_pr5_finding_6(self):
            # A deleted config that never carried a gate setting is not a gate
            # weakening: it still gets the Low manual-review marker.
            helpers.write(os.path.join(self.repo, "ruff.toml"), "line-length = 88\n")
            _commit(self.repo, "add a config file")
            self.base_sha = _git(self.repo, "rev-parse", "HEAD").stdout.strip()
            os.remove(os.path.join(self.repo, "ruff.toml"))
            _commit(self.repo, "delete the config file")
            data = self._review()
            blockers = [f for f in data["findings"]
                        if f["valid"] and f["severity"] in ("High", "Medium")]
            self.assertEqual(blockers, [],
                             f"an unrelated config must not block: {blockers!r}")
            marker = [f for f in data["findings"]
                      if "changed CI/config file" in f["message"]
                      and f["file"] == "ruff.toml"]
            self.assertTrue(marker, f"the Low marker is missing: "
                                    f"{json.dumps(data['findings'])[:600]}")


class TestReviewSecretBindingRenamePr5(unittest.TestCase):
    """Qodo PR#4 finding 4: renaming a secret-looking binding introduces the
    finding, even when the literal it binds to is left untouched.

    A PR that only renames the binding on the line above an unchanged
    multi-line literal changes no line of the value, so the finding is kept
    through the binding's own line — pre-existing debt is still filtered out.
    """

    def setUp(self):
        self.tmp = helpers.tmpdir(self)
        self.ticket_json = _intake_ticket(self.tmp)
        self.repo = helpers.make_git_repo(os.path.join(self.tmp, "repo"))
        self.base_sha = _git(self.repo, "rev-parse", "HEAD").stdout.strip()

    def _write_calc(self, calc):
        with open(os.path.join(self.repo, "calc.py"), "w") as fh:
            fh.write(calc)

    def _review(self):
        out = os.path.join(self.tmp, "review-out", "review.json")
        proc = helpers.run_cli([
            "review", "--target", self.repo, "--ticket", self.ticket_json,
            "--diff-base", self.base_sha, "--out", out])
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return helpers.read_json(out)

    @staticmethod
    def _calc(binding):
        return (
            '"""Tiny calculator."""\n'
            "\n"
            "\n"
            + binding + " = (\n"
            '    "placeholder-value"\n'
            ")\n"
            "\n"
            "\n"
            "def add(a, b):\n"
            "    return a + b\n"
        )

    def test_renamed_binding_keeps_its_finding_pr5_finding_4(self):
        self._write_calc(self._calc("token"))
        _commit(self.repo, "base with another binding name")
        self._write_calc(self._calc("api_key"))
        _commit(self.repo, "rename the binding")
        data = self._review()
        secrets = [f for f in data["findings"]
                   if "secret" in f["message"] and f["file"] == "calc.py"]
        self.assertTrue(secrets, "renaming the binding lost the High finding: "
                                 f"{json.dumps(data['findings'])[:600]}")
        found = secrets[0]
        self.assertEqual(found["severity"], "High")
        self.assertTrue(found["valid"])
        # the reported line stays the value's line; the binding's own line
        # is what this change actually touched.
        self.assertEqual(found["line"], 5)
        self.assertEqual(found["name_line"], 4)

    def test_untouched_binding_debt_still_filtered_pr5_finding_4(self):
        # Same shape, but the rename happens BEFORE the base commit: the
        # debt predates the PR, so it must not block it.
        self._write_calc(self._calc("api_key"))
        _commit(self.repo, "base already carries the binding")
        base_sha = _git(self.repo, "rev-parse", "HEAD").stdout.strip()
        self.base_sha = base_sha
        with open(os.path.join(self.repo, "calc.py"), "a") as fh:
            fh.write("\n\ndef extra():\n    return 1\n")
        _commit(self.repo, "add a clean helper")
        data = self._review()
        secrets = [f for f in data["findings"] if "secret" in f["message"]]
        self.assertEqual(secrets, [],
                         f"pre-existing binding must not block the PR: {secrets!r}")


class TestReviewCoverageScopePr5(unittest.TestCase):
    """Qodo PR#4 finding 7: a fully covered file has coverage data, and a
    test file is outside the measured scope altogether."""

    def setUp(self):
        self.tmp = helpers.tmpdir(self)
        self.ticket = {"id": "TF-TEST-001", "title": "Add a helper",
                       "source": "ticket.json", "acceptance_criteria": ["x"]}
        self.repo = helpers.make_git_repo(os.path.join(self.tmp, "repo"))
        self.cov = os.path.join(self.tmp, "coverage.json")

    def _write_cov(self, files):
        helpers.write(self.cov, json.dumps(
            {"totals": {"percent_covered": 91.2},
             "files": {name: {"missing_lines": lines}
                       for name, lines in files.items()}}))
        return self.cov

    def _touch(self, rel, body):
        with open(os.path.join(self.repo, rel), "a") as fh:
            fh.write(body)

    def _review(self, cover):
        real = review_module.run_cmd

        def guard(argv, **kwargs):
            if "trace" in argv:
                raise AssertionError(
                    "the review must not re-run the suite under trace when "
                    "--coverage-json is given")
            return real(argv, **kwargs)

        with unittest.mock.patch.object(review_module, "run_cmd", guard):
            return review_module.review_target(Path(self.repo), self.ticket,
                                               coverage_json=cover)

    def test_fully_covered_file_has_no_missing_data_note_pr5_finding_7(self):
        self._touch("calc.py", "\n\ndef unused(x):\n    return x * 2\n")
        report = self._review(self._write_cov({"calc.py": []}))
        self.assertEqual(
            [f for f in report["findings"] if "no coverage data" in f["message"]], [],
            f"a fully covered file was reported as unmeasured: "
            f"{json.dumps(report['findings'])[:600]}")

    def test_modified_test_file_gets_no_coverage_note_pr5_finding_7(self):
        self._touch("tests/test_calc.py",
                    "\n\ndef test_extra():\n    self.assertEqual(1, 1)\n")
        report = self._review(self._write_cov({"calc.py": []}))
        notes = [f for f in report["findings"]
                 if "coverage" in f["message"] and "tests/" in f["file"]]
        self.assertEqual(notes, [],
                         f"test files are outside the measured scope: {notes!r}")

    def test_unmeasured_source_file_still_flagged_pr5_finding_7(self):
        # A package file absent from the report is still reported: the note
        # is scoped, it is not removed.
        self._touch("calc.py", "\n\ndef unused(x):\n    return x * 2\n")
        report = self._review(self._write_cov({"other.py": [1]}))
        missing = [f for f in report["findings"]
                   if "no coverage data" in f["message"]]
        self.assertEqual([f["file"] for f in missing], ["calc.py"],
                         f"unexpected findings: {json.dumps(report['findings'])[:600]}")


class TestReviewWorkflowParsingPr5(unittest.TestCase):
    """The step splitter itself: where a step starts, where it stops, and
    which of its lines a comment disables."""

    def test_a_steps_block_without_one_yields_no_step(self):
        self.assertEqual(
            review_module._workflow_steps(["name: gate\n", "on: [push]\n"]), [])

    def test_a_line_before_the_first_item_is_context_not_a_step(self):
        steps = review_module._workflow_steps([
            "jobs:\n",
            "  gate:\n",
            "    steps:\n",
            "      # steps of the gate job\n",
            "      - name: Run the factory gate\n",
            "        run: python -m ticketforge gate --review review.json\n",
        ])
        self.assertEqual([step[0][1].strip() for step in steps],
                         ["- name: Run the factory gate"])
        self.assertEqual([lineno for lineno, _line in steps[0]], [5, 6])

    def test_the_steps_block_ends_at_the_next_key(self):
        # A second job in the same file: its keys are indented less than the
        # steps, so they cannot belong to the first job's last step.
        steps = review_module._workflow_steps([
            "jobs:\n",
            "  gate:\n",
            "    steps:\n",
            "      - name: Run the factory gate\n",
            "        run: python -m ticketforge gate --review review.json\n",
            "  monitor:\n",
            "    runs-on: ubuntu-latest\n",
            "    steps:\n",
            "      - name: Monitor\n",
            "        run: python -m ticketforge monitor\n",
        ])
        self.assertEqual([step[0][1].strip() for step in steps],
                         ["- name: Run the factory gate", "- name: Monitor"])
        self.assertEqual([lineno for lineno, _line in steps[0]], [4, 5])


class TestReviewUnpackedTargetPr5(unittest.TestCase):
    """An unpacking target is examined element by element, but the value it
    binds is not a literal: no secret is reported where there is none."""

    def setUp(self):
        self.tmp = helpers.tmpdir(self)
        self.ticket_json = _intake_ticket(self.tmp)

    def _review(self, name, calc):
        target = helpers.make_target(os.path.join(self.tmp, name), {
            "calc.py": calc, "tests/__init__.py": ""})
        proc, path = _run_review(self.tmp, target, self.ticket_json)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return helpers.read_json(path)

    def test_unpacked_tuple_target_is_examined_without_a_false_positive(self):
        data = self._review("unpack-target", (
            '"""Tiny calculator."""\n'
            "\n"
            "\n"
            '(self.api_key, other) = ("supersecret123", "plain")\n'
            "\n"
            "\n"
            "def add(a, b):\n"
            "    return a + b\n"
        ))
        self.assertEqual([f for f in data["findings"] if "secret" in f["message"]],
                         [], f"an unpacked tuple is not a literal binding: "
                            f"{json.dumps(data['findings'])[:600]}")

    def test_attribute_assignment_still_reports_a_secret(self):
        # The Attribute branch of the same scan does report: the name is
        # secret-looking and the value is a literal.
        data = self._review("attribute-target", (
            '"""Tiny calculator."""\n'
            "\n"
            "\n"
            "class Ledger:\n"
            "    api_key = \"supersecret123\"\n"
        ))
        secrets = [f for f in data["findings"] if "secret" in f["message"]]
        self.assertEqual([f["line"] for f in secrets], [5],
                         f"attribute secret misreported: {json.dumps(secrets)[:400]}")
        self.assertEqual(secrets[0]["severity"], "High")
        self.assertTrue(secrets[0]["valid"])


class TestReviewDocstringSpansPr5(unittest.TestCase):
    """Qodo PR#4 finding 3: the docstring spans the resolver must not edit."""

    def test_docstring_line_numbers_cover_the_whole_docstring(self):
        self.assertEqual(
            review_module.docstring_line_numbers(
                '"""Module."""\n'
                "\n"
                "\n"
                "def add(a, b):\n"
                '    """Sum.\n'
                "\n"
                "    More.\n"
                '    """\n'
                "    return a + b\n"
            ),
            {1, 5, 6, 7, 8})

    def test_docstring_line_numbers_empty_for_a_file_that_does_not_parse(self):
        self.assertEqual(
            review_module.docstring_line_numbers("def broken(:\n"), set())


class TestReviewShortSecretLiteralPr5(unittest.TestCase):
    """A secret-looking name bound to a short literal is not a secret: there
    is nothing in it to leak."""

    def setUp(self):
        self.tmp = helpers.tmpdir(self)
        self.ticket_json = _intake_ticket(self.tmp)

    def _review(self, name, calc):
        target = helpers.make_target(os.path.join(self.tmp, name), {
            "calc.py": calc, "tests/__init__.py": ""})
        proc, path = _run_review(self.tmp, target, self.ticket_json)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return helpers.read_json(path)

    def test_short_literal_is_not_a_secret(self):
        data = self._review("short-target", (
            '"""Tiny calculator."""\n'
            "\n"
            "\n"
            'api_key = "short"\n'
            "\n"
            "\n"
            "def add(a, b):\n"
            "    return a + b\n"
        ))
        self.assertEqual([f for f in data["findings"] if "secret" in f["message"]],
                         [], f"a short literal is not a secret: "
                            f"{json.dumps(data['findings'])[:600]}")

    def test_a_parameter_default_that_is_too_short_is_not_a_secret(self):
        data = self._review("short-default-target", (
            '"""Tiny calculator."""\n'
            "\n"
            "\n"
            "def connect(password=\"short\"):\n"
            "    return password\n"
        ))
        self.assertEqual([f for f in data["findings"] if "secret" in f["message"]],
                         [], f"a short default is not a secret: "
                            f"{json.dumps(data['findings'])[:600]}")

    def test_a_keyword_default_that_is_too_short_is_not_a_secret(self):
        data = self._review("short-keyword-target", (
            '"""Tiny calculator."""\n'
            "\n"
            "\n"
            "def connect(*, api_key=\"nope\"):\n"
            "    return api_key\n"
        ))
        self.assertEqual([f for f in data["findings"] if "secret" in f["message"]],
                         [], f"a short keyword default is not a secret: "
                            f"{json.dumps(data['findings'])[:600]}")



if __name__ == "__main__":
    unittest.main()
