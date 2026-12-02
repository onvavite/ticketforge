---
id: TF-001
title: Add --json flag to ledger list
change_type: add-cli-flag
command: list
flag: --json
flag_help: Output entries as JSON
target_file: ledger.py
data_loader: load_entries
acceptance_criteria:
  - "ledger list --json outputs valid JSON"
  - "ledger list without --json keeps plain output"
  - "existing tests still pass"
---

Add a `--json` flag to the `list` command of the ledger demo app so that
`ledger list --json` prints the entries as a JSON array. The default plain
output must stay unchanged when the flag is absent.
