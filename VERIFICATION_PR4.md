# VERIFICATION_PR4.md — real verification of the PR #4 tree

Every block below is a command actually run in
`/home/hatch/workspace/ticketforge-pr4` on 2026-12-03, with the output it
printed. Nothing here is estimated or reconstructed. `git` is not available
in this folder (it is a plain copy of `main`, not a repository), so the
coordinator's `git diff` after branch creation is the authoritative file
list; the "Files changed" list in `PR_BODY.md` comes from the edit record
of this session.

## 1. Full test suite with coverage

```
$ TICKETFORGE_COVERAGE=1 .venv/bin/python -m coverage run --parallel-mode -m pytest tests/ -q
............................................................. [ 35%]
........................................................................ [ 76%]
.........................................                              [100%]
174 passed, 13 subtests passed in 154.63s (0:02:34)
```

Baseline on the untouched tree, same command shape (no coverage):
`148 passed, 1 xfailed, 13 subtests passed in 135.86s`.

The single `expectedFailure` marker (finding #2's stale marker on
`test_review_flags_uncovered_modified_lines`) is gone: that test now
passes for real, so it is counted in the 174.

Per-file test counts (`.venv/bin/python -m pytest <file> -q --collect-only`,
which sums to 174):

| file | tests |
| --- | --- |
| tests/test_cli.py | 16 |
| tests/test_coverage_config.py | 2 |
| tests/test_gate.py | 24 |
| tests/test_implement.py | 18 |
| tests/test_intake.py | 14 |
| tests/test_investigate.py | 10 |
| tests/test_monitor.py | 14 |
| tests/test_plan.py | 9 |
| tests/test_resolve.py | 14 |
| tests/test_review.py | 40 |
| tests/test_smoke.py | 2 |
| tests/test_ticketforge.py | 11 |
| **total** | **174** |

25 of the 174 are new in this PR (2 in `tests/test_coverage_config.py`,
20 in `tests/test_review.py`, 3 in `tests/test_gate.py`); the other 149 are
the pre-existing 148 passing tests plus the one that used to xfail.

## 2. Package coverage (finding #1's observable effect)

```
$ .venv/bin/python -m coverage combine -q && .venv/bin/python -m coverage report
Name                         Stmts   Miss  Cover
------------------------------------------------
ticketforge/__init__.py          1      0   100%
ticketforge/__main__.py         36      4    89%
ticketforge/changes.py         104     23    78%
ticketforge/cli.py               7      0   100%
ticketforge/common.py          131      9    93%
ticketforge/gate.py            121      8    93%
ticketforge/implement.py         37      0   100%
ticketforge/intake.py            25      0   100%
ticketforge/investigate.py       91      3    97%
ticketforge/monitor.py          101      3    97%
ticketforge/plan.py              45      0   100%
ticketforge/pr.py               111     61    45%
ticketforge/resolve.py          113      8    93%
ticketforge/review.py           396     29    93%
ticketforge/run.py              207     41    80%
ticketforge/testgen.py           65      1    98%
------------------------------------------------
TOTAL                         1591    190    88%
```

Two things this proves:

1. **Package total 88 % ≥ 0.80** — the gate floor, measured on the shipped
   package only.
2. **Every row starts with `ticketforge/`** — no `tests/` row is present.
   Before the fix the same run produced `2750` statements / `91 %`,
   inflated by the executed test files; measured package-only on the
   pre-fix tree the same suite gave `1430` statements / `85 %`.

## 3. Regression test for finding #1 really fails without the fix

The `[tool.coverage.run]` block was removed from `pyproject.toml`, the test
was re-run, then the block was restored:

```
$ .venv/bin/python -m pytest tests/test_coverage_config.py -q     # block removed
FAILED tests/test_coverage_config.py::TestCoverageScopePr4::test_coverage_report_is_package_only_pr4_finding_1
FAILED tests/test_coverage_config.py::TestCoverageScopePr4::test_pyproject_scopes_coverage_to_the_package_pr4_finding_1
E       AssertionError: None != ['ticketforge'] : coverage must be scoped to the shipped package, not the whole tree
2 failed in 4.87s

$ .venv/bin/python -m pytest tests/test_coverage_config.py -q     # block restored
..
2 passed in 3.62s
```

## 4. Lint

```
$ .venv/bin/ruff check ticketforge tests
All checks passed!
```

## 5. The factory still runs end to end on the demo app (AGENTS.md rule 11)

Real (non dry-run) pipeline on a throwaway copy of `examples/demo-app`, so
nothing in this folder is touched:

```
$ .venv/bin/python -m ticketforge run examples/demo-ticket.md \
      --target /tmp/tf-pr4-demo/demo-app --out /tmp/tf-pr4-demo/out2
run: gate PASS — report in /tmp/tf-pr4-demo/out2
EXIT=0
```

`/tmp/tf-pr4-demo/out2/gate-verdict.json`:

```json
{
  "pass": true,
  "ticket": { "id": "TF-001", "title": "Add --json flag to ledger list",
              "source": "examples/demo-ticket.md", "change_type": "add-cli-flag" },
  "checks": { "no_open_valid_high_medium": true, "tests_pass": true,
              "coverage_at_least_0.80": true },
  "open_valid_high_medium": 0,
  "tests_pass": true,
  "coverage": 0.9594594594594594,
  "coverage_threshold": 0.8,
  "reason": "all checks passed"
}
```

The review it produced carries the new report field and no valid
High/Medium finding:

```
config_files: []
summary: {'high': 0, 'medium': 0, 'low': 1, 'open_valid_high_medium': 0}
  Low True ledger.py 80 line exceeds 100 characters (129)
```

## 6. Self-review of this tree with the new reviewer

```
$ .venv/bin/python -m ticketforge review --target . \
      --ticket /tmp/tf-self-ticket.json --out /tmp/tf-self-review.json
review: 0 High, 1 Medium, 62 Low (1 valid High/Medium open)
```

Valid High/Medium: **1**, and it is pre-existing debt in a file this PR
does not touch — `tests/test_resolve.py:120`, a marker inside a comment of
an old test. It cannot block this PR: with `--diff-base` (PR scope, the
mode the gate workflow uses) only lines the PR changed are reviewed, which
is exactly finding #6's fix. The remaining 62 findings are Low: long lines
(52 valid) and invalid "possible secret assigned from a call" /
"unused import" notes (10).

## 7. Tree left clean

After the runs above, `.coverage*`, `.pytest_cache/`, `.ruff_cache/` and
every `__pycache__` were removed; `coverage.xml` was never produced. The
files this session created on purpose and keeps are `PLAN_PR4.md`,
`PR_BODY.md`, `VERIFICATION_PR4.md`, `tests/test_coverage_config.py` and
the edits listed in `PR_BODY.md`.