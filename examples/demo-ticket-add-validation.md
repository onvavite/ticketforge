---
id: TF-003
title: Reject non-positive amounts in ledger add
change_type: add-validation
target_file: ledger.py
function_name: cmd_add
validation_code: |
  if amount <= 0:
      raise ValueError("amount must be positive")
invalid_input: "0, 'x'"
expected_error: ValueError
acceptance_criteria:
  - "cmd_add(0, 'x') raises ValueError"
  - "existing tests still pass"
---

Guard `cmd_add` against non-positive amounts: adding zero or a negative
amount must raise `ValueError` instead of writing a bogus entry.
