# PR #4 — Fix the Qodo PR #3 review (10 findings)

**Spec:** `BRIEF_PR4.md` + `QODO_PR3_REVIEW.md` (source of truth for the 10 findings).
**Working dir:** `/home/hatch/workspace/ticketforge-pr4` — the only folder touched. No `git` command in it,
nothing pushed to GitHub, no branch, no PR.

**Goal:** fix all 10 findings, each with its own regression test that fails before the fix and passes after,
keeping the suite green, `ticketforge/` coverage ≥ 0.80 and `ruff check ticketforge tests` clean.

**Method:** writing-plans → test-driven-development (test first, then the fix) →
verification-before-completion (real commands + outputs recorded in `VERIFICATION_PR4.md`).

**Order:** #1, #2, #3, #4 (HIGH) → #5, #8, #7 (MEDIUM) → #6, #9, #10 (MEDIUM/LOW).

## Global constraints

- Stdlib only, Python 3.11+. No third-party dependency, no new config file type.
- One ticket = one change: no opportunistic refactor outside the 10 findings.
- Coverage floor stays 0.80; severity mapping unchanged (valid High/Medium block, Low report-only).
- Every new behavior ships a test named for its finding (`..._pr4_finding_N`) or marked
  `# Qodo PR#3 finding N`.
- `.cover` parsing is position-based (verified empirically, see Repo facts).
- **Self-review trap (discovered while planning):** this PR edits `ticketforge/review.py` and
  `tests/*.py`, and the gate reviews the PR checkout. Any line I add that contains a bare
  `TODO`/`FIXME`/`XXX`/`HACK` token in a **docstring** is now flagged Medium valid by finding #10
  and would refuse this very PR. So: no such token in any docstring or comment I write — the rule is
  described in prose as "unresolved markers" instead. Marker text inside plain string literals stays
  legitimate (the reviewer still ignores those), so regression-test fixtures may use them freely.
- Do not weaken the gate from inside this PR (no `continue-on-error`, no lower `fail-under`, keep the
  `ticketforge gate` invocation) — finding #9 scans workflows and would flag our own workflow edit.

## Repo facts (measured before planning, not assumed)

| Fact | Evidence |
| --- | --- |
| `.cover` format | `cat -A` on a real run: line N of `X.cover` is source line N; a line starting with `>>>>>>` is an executable line never executed. **No line number after the marker** — the int parse in `measure_coverage` always raised `ValueError`. |
| `.cover` naming | `calc.cover` → `calc.py`; `tests.test_calc.cover` → `tests/test_calc.py` (skipped, `rel.startswith("tests/")`). Module→path reconstruction stays as is. |
| `run_cmd` timeout | `common.run_cmd` calls `subprocess.run(..., timeout=...)` with no catch → `TimeoutExpired` propagates out of `measure_coverage`. |
| baseline suite | `148 passed, 1 xfailed, 13 subtests` (BRIEF_PR4, re-run here: task `buhlionqh`). |
| baseline coverage | package `ticketforge/` 85 %; package+tests 91 % (the aggregate is exactly finding #1). |
| No docstring markers exist today | grep over `ticketforge/`, `tests/`, `examples/` → markers only in comments, string literals and regexes. Finding #10 cannot break the pipeline tests. |

## File map

| File | Responsibility after this PR |
| --- | --- |
| `pyproject.toml` | coverage scoping: `[tool.coverage.run] source = ["ticketforge"]`, `parallel = true` (finding #1) |
| `ticketforge/review.py` | `.cover` positional parse; secret spans + `end_line`; parameter defaults + concatenated literals; timeout-safe measurement; `--coverage-json` consumer; rename-only filter; CI/config review; docstring markers (findings #2,#4,#5,#6,#7,#8,#9,#10) |
| `ticketforge/gate.py` | `cmd_gate_pr` verifies local HEAD == PR head before reviewing (finding #3) |
| `.github/workflows/gate.yml` | step order: smoke → tests+coverage → review the checkout with `--coverage-json` → gate verdict (finding #7) |
| `tests/test_review.py` | regression tests for #2,#4,#5,#6,#7,#8,#9,#10 |
| `tests/test_gate.py` | regression tests for #3 |
| `tests/test_coverage_config.py` (new) | regression test for #1 (package-only coverage report) |
| `PLAN_PR4.md`, `PR_BODY.md`, `VERIFICATION_PR4.md` | deliverables in this folder |

---

## Task 1 — HIGH #1: coverage is inflated by the test files

**Files:** modify `pyproject.toml`; create `tests/test_coverage_config.py`.

**Approach:** put the scope in the config so every `coverage run` — the outer pytest run, the
subprocess CLI runs in `tests/helpers.py`, and local usage — measures the package only. The
`--parallel-mode` flags already on the command lines stay valid (equivalent to `parallel = true`) and
`coverage combine` keeps merging the per-process data files.

- [x] **Step 1: write the failing test** — `tests/test_coverage_config.py`, class
  `TestCoverageScopePr4`, `test_coverage_report_is_package_only_pr4_finding_1`:
  `coverage run --parallel-mode -c "import ticketforge.review, ticketforge.gate"` with
  `COVERAGE_FILE` pointed at a temp dir (never the repo, keeps the tree clean), then
  `coverage combine` + `coverage report`; assert every reported module path starts with
  `ticketforge/` (or is `TOTAL`) and the total is > 0.
  `test_pyproject_scopes_coverage_to_the_package_pr4_finding_1`: parse `pyproject.toml` with
  `tomllib`; assert `[tool.coverage.run] source == ["ticketforge"]` and `parallel is True`.
  Skip the subprocess test when `coverage` is not importable (the clean-checkout contract lists only
  pytest + ruff as preinstalled).
- [x] **Step 2: run it, watch it fail** — `.venv/bin/python -m pytest tests/test_coverage_config.py -q`
  → the report lists `tests/…` rows and the config key is missing.
- [x] **Step 3: implement** — append to `pyproject.toml`:
  ```toml
  [tool.coverage.run]
  # The gate's coverage floor must measure the shipped package only: an
  # unrestricted run counts executed test files too and can push the
  # aggregate over 0.80 while a package module stays uncovered.
  source = ["ticketforge"]
  parallel = true
  ```
- [x] **Step 4: verify** — `.venv/bin/python -m pytest tests/test_coverage_config.py -q` passes, and
  the brief's own commands now give the package number:

  ```
  $ TICKETFORGE_COVERAGE=1 .venv/bin/python -m coverage run --parallel-mode -m pytest tests/ -q
  $ .venv/bin/python -m coverage combine -q && .venv/bin/python -m coverage report
  ```
  → `ticketforge/` total only (≈ 85 %, no `tests/` rows). Recorded in `VERIFICATION_PR4.md`.

## Task 2 — HIGH #2: uncovered modified lines never block

**Files:** modify `ticketforge/review.py` (`measure_coverage`), `tests/test_review.py`.

**Approach:** the `.cover` file mirrors the source line by line, so a `>>>>>>` at file position N is
line N. Count positions instead of parsing a number out of the text.

- [x] **Step 1: flip the test** — remove `@unittest.expectedFailure` and the stale KNOWN BUG comment
  from `TestReviewGitRepo.test_review_flags_uncovered_modified_lines` (keep the assertions).
- [x] **Step 2: run it, watch it fail** — `pytest tests/test_review.py::TestReviewGitRepo -q`
  → still fails (missed is empty).
- [x] **Step 3: implement** in `measure_coverage`: iterate with `enumerate(lines, start=1)`;
  a line starting with `>>>>>>` adds its position to `missed_lines` and to `total`; a line matching
  `^\s*\d+:` adds to `total` and `covered`. Module→relpath reconstruction and the `tests/` exclusion
  are untouched.
- [x] **Step 4: verify** — the test passes (Medium, valid, on the appended helper's line); the full
  suite stays green.

## Task 3 — HIGH #3: the gate `--pr` can inspect the wrong commit

**Files:** modify `ticketforge/gate.py` (`cmd_gate_pr`), `tests/test_gate.py`.

**Approach:** after `gh api` returns the PR, compare the local HEAD with `pr["head"]["sha"]` and
refuse before any review or test run. No isolated fetch/checkout (the brief's chosen fix).

- [x] **Step 1: write the failing tests** — `TestGatePrModePr4` in `tests/test_gate.py`:
  - `test_gate_pr_refuses_when_local_head_differs_pr4_finding_3`: stub `gh` with a shell script on
    `PATH` that prints a PR whose `head.sha` is *not* the repo HEAD; run
    `gate --pr 1 --repo <repo>` with `GITHUB_REPOSITORY=onvavite/fake`; assert exit 2, stderr names
    the HEAD mismatch, and **no** verdict file / no `.ticketforge-pr-*.json` left in the repo.
  - `test_gate_pr_proceeds_when_head_matches_pr4_finding_3`: same stub with `base.sha = HEAD~1` and
    `head.sha = HEAD`; assert the run gets past the check (exit 0 with a verdict file, or 3 with a
    refusal reason — never 2, and never the HEAD message).
- [x] **Step 2: run them, watch them fail** — current code happily reviews the wrong checkout
  (exit 0 / 3, no mismatch message).
- [x] **Step 3: implement** — `gate.py` imports `run_cmd`; in `cmd_gate_pr`, right after the PR fetch:
  `git -C <repo> rev-parse HEAD`; on failure → `UsageError`; when
  `head_sha != local_head` → `UsageError` naming both SHAs and telling the user to check out the PR
  branch. Placed **before** `write_json(ticket_path, …)` so a refused check leaves no artifact.
- [x] **Step 4: verify** — both tests pass, `TestGateRunMode`/`TestGateErrors` unaffected.

## Task 4 — HIGH #4: secrets in edited multi-line calls bypass the gate

**Files:** modify `ticketforge/review.py` (`_secret_value_finding`, `_check_secret_target`,
`_ast_secret_findings`, `review_target`), `tests/test_review.py`.

**Approach:** report the value node's own span and keep a finding when that span crosses a modified
line.

- [x] **Step 1: write the failing tests** — `TestReviewSecretSpansPr4`:
  - `test_secret_added_in_multiline_call_flagged_pr4_finding_4`: multi-line call in the base commit,
    PR adds `api_key="supersecret123",` on a continuation line → High valid, `line` = that line,
    `end_line >= line`.
  - `test_secret_on_changed_continuation_line_flagged_pr4_finding_4`: parenthesised assignment,
    PR rewrites only the continuation line holding the literal → High valid.
  - `test_secret_spanning_several_lines_flagged_pr4_finding_4`: implicit concatenation across lines,
    PR changes only the last literal → High valid (span crosses the changed line).
- [x] **Step 2: run them, watch them fail** — the finding is either dropped (line not in `modified`)
  or reported on the opening line.
- [x] **Step 3: implement** — `_secret_value_finding(value, name, rel)` no longer takes a line: each
  returned finding carries `"line": value.lineno` and `"end_line": value.end_lineno or value.lineno`
  (helper `_secret_finding`). `_check_secret_target(target, value, rel, findings)` drops the lineno
  parameter. `_ast_secret_findings` passes `kw.value` for keyword arguments (not `node`), and
  `node.value` for assignments/annotated assignments. In `review_target`, the PR filter becomes
  `any(f["line"] <= ln <= f.get("end_line", f["line"]) for ln in modified[f["file"]])`.
  Existing `test_review_flags_hardcoded_secret_as_high` (line == 3 for a simple assignment) is
  unaffected: `value.lineno` is 3.
- [x] **Step 4: verify** — new tests pass; the pre-existing diff-base and precision tests stay green.

## Task 5 — MEDIUM #5: secrets in function default values

**Files:** modify `ticketforge/review.py` (`_ast_secret_findings`), `tests/test_review.py`.

- [x] **Step 1: write the failing test** — `TestReviewSecretDefaultsPr4`,
  `test_secret_in_parameter_default_flagged_pr4_finding_5`: a non-git target with
  `def connect(password="hunter2hunter2")`, `def connect(*, api_key="sk-live-abcdef123456")` and
  `f = lambda token="hunter2hunter2": token` → a High valid finding per secret-looking default,
  reported on the default value's line; plus `def connect(retries=3)` → no finding.
- [x] **Step 2: run it, watch it fail** (0 findings today).
- [x] **Step 3: implement** — in `_ast_secret_findings`, handle `ast.FunctionDef`,
  `ast.AsyncFunctionDef` and `ast.Lambda`: pair `(args.posonlyargs + args.args)[-len(defaults):]`
  with `args.defaults`, and `args.kwonlyargs` with `args.kw_defaults` (skipping `None`); for each
  secret-looking parameter name call `_secret_value_finding(default, arg.arg, rel)`.
- [x] **Step 4: verify** — the new test passes and the string-literal precision test is unaffected.

## Task 6 — MEDIUM #8: concatenated secrets escape

**Files:** modify `ticketforge/review.py` (`_secret_value_finding`), `tests/test_review.py`.

- [x] **Step 1: write the failing test** — `TestReviewConcatenatedSecretsPr4`:
  - `test_concatenated_literal_secret_flagged_pr4_finding_8`: `api_key = "supersecret" + "1234"` → High valid.
  - `test_dynamic_expression_not_flagged_as_secret_pr4_finding_8`: `api_key = "prefix-" + get_key()` → no finding.
- [x] **Step 2: run them, watch the first fail** (no finding today).
- [x] **Step 3: implement** — a `BinOp` branch between `IfExp` and `Call`: `ast.literal_eval` in
  `try/except (ValueError, TypeError, SyntaxError)`; a `str` result of length ≥ 8 → High valid on the
  whole `BinOp` span; anything not statically evaluable → `None`. Branch order ends up Constant,
  IfExp, BinOp, Call, else None.
- [x] **Step 4: verify** — both tests pass.

## Task 7 — MEDIUM #7: the review reruns the whole suite under `trace`

**Files:** modify `ticketforge/review.py` (`measure_coverage` wrapper + `review_target` +
`cmd_review` + `main`), `.github/workflows/gate.yml`, `tests/test_review.py`.

- [x] **Step 1: write the failing tests** — `TestReviewCoverageJsonPr4`:
  - `test_review_survives_coverage_timeout_pr4_finding_7`: patch `review.run_cmd` so only the
    `trace` invocation raises `subprocess.TimeoutExpired`, call `review_target` on a git repo with a
    modified line → no exception, and a Low **invalid** finding whose message contains
    "coverage measurement timed out".
  - `test_review_reads_coverage_json_pr4_finding_7`: git repo with a modified line; a hand-written
    `coverage.json` `{"totals": {...}, "files": {"calc.py": {"missing_lines": [13]}}}` → Medium valid
    on `calc.py:13`, and a `run_cmd` guard asserting no `trace` subprocess was started.
  - `test_review_reports_file_missing_from_coverage_json_pr4_finding_7`: a second modified file with
    no entry in the JSON → Low invalid "no coverage data for <file>".
- [x] **Step 2: run them, watch them fail** (no such option / signature today).
- [x] **Step 3: implement**
  - `_measure_coverage(target) -> (ratio, missed, failure)` wraps the existing body; the
    `subprocess.TimeoutExpired` case returns `(0.0, {}, "coverage measurement timed out …")`.
    `measure_coverage(target) -> (ratio, missed)` stays the public 2-tuple for `run.py`.
  - `_missing_lines_from_coverage_json(path) -> (missed, ratio)`: reads `files[*]["missing_lines"]`,
    keyed by relative path, normalising separators and matching by suffix as a fallback; `totals`
    gives the ratio when present.
  - `review_target(target, ticket, base=None, coverage_json=None)` and
    `cmd_review(..., coverage_json=None)`; `review --coverage-json <path>` in `main`.
  - Coverage block: when `coverage_json` is given, read it (a missing/invalid file → `UsageError`);
    for each modified file with no entry emit the Low invalid "no coverage data for <file>"; otherwise
    intersect `missing_lines` with `modified`. When no JSON is given, keep the `trace` fallback and
    add the Low invalid timeout finding on failure. Never crash.
  - `.github/workflows/gate.yml`: reorder to smoke → measure tests+coverage → review the checkout
    with `--coverage-json /tmp/gate-work/coverage.json` → gate verdict, and comment why (the
    coverage step now precedes the review and the trace run is the local fallback).
- [x] **Step 4: verify** — the new tests pass; the suite stays green; grep the workflow to confirm
  the new order and that the `ticketforge gate` invocation survived.

## Task 8 — MEDIUM #6: renamed files block clean PRs

**Files:** modify `ticketforge/review.py` (`review_target`), `tests/test_review.py`.

- [x] **Step 1: write the failing test** — `test_rename_only_pr_does_not_flag_old_debt_pr4_finding_6`:
  base commit has a pre-existing `# TODO` comment in `calc.py`; `git mv calc.py ledger.py`;
  review with `--diff-base` → 0 valid High/Medium findings, and the Low invalid
  "no modified Python lines found" marker is still present.
- [x] **Step 2: run it, watch it fail** (the pre-existing marker becomes a valid Medium today).
- [x] **Step 3: implement** — the PR line filter runs on `base is not None` instead of
  `base is not None and modified`; the `elif is_git:` "no modified Python lines" branch is unchanged,
  so a rename-only PR still gets its non-blocking marker and never an empty-looking pass.
- [x] **Step 4: verify** — the new test passes and the unchanged-line diff-base tests still hold.

## Task 9 — MEDIUM #9: workflow changes evade the review

**Files:** modify `ticketforge/review.py` (`git_changed_files` split, new `_config_findings`,
`review_target`, report), `tests/test_review.py`.

- [x] **Step 1: write the failing tests** — `TestReviewConfigFilesPr4`:
  - `test_gate_weakening_fail_under_flagged_medium_pr4_finding_9`: `tests.yml` changes
    `--fail-under=80` to `--fail-under=50` → Medium valid, message names `fail-under` and the value.
  - `test_cosmetic_workflow_change_is_low_only_pr4_finding_9`: a comment line added to a workflow →
    no valid High/Medium, but a Low invalid "changed CI/config file — manual review: …" is present.
  - `test_config_files_listed_in_report_pr4_finding_9`: the report carries a top-level
    `config_files` listing the examined path.
- [x] **Step 2: run them, watch them fail** (config files are invisible today).
- [x] **Step 3: implement**
  - `_changed_paths(target, base) -> (relpaths, from_status)` holds the current
    `git_changed_files` logic; `git_changed_files` filters `.py`, and the new
    `git_changed_config_files` filters paths under `.github/` or ending in `.yml/.yaml/.toml`.
    Same fallback `git status --porcelain` behaviour when there is no HEAD diff.
  - `_config_findings(target, paths, base)`: for each changed config file, read the current text and
    the base text (`git show <base|HEAD>:<rel>`, "" when absent); a line that already existed in the
    base text is not a gate weakening. Flag `fail-under < 80` (Medium valid), `continue-on-error: true`
    in a workflow that invokes `ticketforge gate` (Medium valid), and the removal of the
    `ticketforge gate` invocation (Medium valid). Every examined file also gets the Low invalid
    "changed CI/config file — manual review: <rel>" marker.
  - `review_target` runs this **after** the PR line filter (the file set already comes from the
    diff, so no pre-existing config debt is scanned) and adds `config_files` to the report.
- [x] **Step 4: verify** — the new tests pass; the report still satisfies the schema tests.

## Task 10 — LOW #10: markers in docstrings no longer block

**Files:** modify `ticketforge/review.py` (`_todo_findings`, module docstring), `tests/test_review.py`.

- [x] **Step 1: write the failing test** —
  `test_marker_in_docstring_flagged_medium_pr4_finding_10`: module docstring on lines 1-4 with a
  marker on line 3, function docstring on lines 6-9 with a marker on line 8 → two Medium valid
  findings on exactly lines 3 and 8; `test_marker_in_plain_string_still_ignored_pr4_finding_10`
  (the existing precision test) must keep passing.
- [x] **Step 2: run it, watch it fail** (0 findings today).
- [x] **Step 3: implement** — `_todo_findings(text, rel, tree)` keeps the comment-token pass, keeps
  the non-parsing fallback, and adds `_docstring_todo_findings(tree, rel)`: walk the AST, take the
  first `Expr(Constant(str))` of a module/class/function body, match `TODO_RE` inside it and report
  `doc.lineno + doc.value[:match.start()].count("\n")`. Update the module docstring (rule text now
  says markers in comments **and docstrings** count; plain string literals stay ignored) — phrased
  without the bare token per the global constraint above.
- [x] **Step 4: verify** — the new test and the precision test both pass.

## Final verification (task 11)

- [ ] Full suite with coverage: `TICKETFORGE_COVERAGE=1 .venv/bin/python -m coverage run --parallel-mode -m pytest tests/ -q`
- [ ] Combine + package report: `.venv/bin/python -m coverage combine -q && .venv/bin/python -m coverage report` (must show `ticketforge/` ≥ 80 %)
- [ ] Lint: `.venv/bin/ruff check ticketforge tests`
- [ ] Tree left clean: no `.coverage*`, `coverage.xml`, `__pycache__`, `.pytest_cache` in this folder
- [ ] Write `PR_BODY.md` (per-finding fixes + proof, before/after counts, coverage, honest caveats) and `VERIFICATION_PR4.md` (exact commands + outputs)
- [ ] Re-run the factory on the demo app once (`python -m ticketforge run …`) to prove the PR-scope
      review plus the gate still pass end to end on the proving ground (AGENTS.md rule 11)

## Review focus (inputs the spec implies but no task tests directly)

| Input / failure mode | Expected behaviour | Pinned by |
| --- | --- | --- |
| `review --coverage-json` pointed at a missing or malformed file | clear usage error (exit 2), never a silent pass | Task 7 Step 1's third test + `--coverage-json` guard |
| A PR that only deletes a workflow's `ticketforge gate` step | Medium valid naming the removal, gate refuses | Task 9 Step 1 (fail-under + cosmetic tests) plus the removal branch |
| A gate workflow step that gains `continue-on-error: true` | Medium valid, gate refuses | Task 9 Step 1 |
| A secret in a keyword argument of a call spanning lines, where only the closing line moved | still flagged (span intersection, not a single line) | Task 4 Step 1 (third test) |
| A PR touching a `.py` file that is neither importable nor a target module | no crash, no bogus findings | existing precision tests, re-run at Task 11 |