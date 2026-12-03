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


if __name__ == "__main__":
    unittest.main()
