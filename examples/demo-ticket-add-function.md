---
id: TF-002
title: Add average helper to ledger
change_type: add-function
target_file: ledger.py
function_name: average_amount
function_body: |
  def average_amount():
      """Return the average entry amount, 0.0 when the ledger is empty."""
      entries = load_entries()
      if not entries:
          return 0.0
      return sum(entry["amount"] for entry in entries) / len(entries)
smoke_call: average_amount()
smoke_expected: 0.0
acceptance_criteria:
  - "average_amount() returns 0.0 on an empty ledger"
  - "existing tests still pass"
---

Add an `average_amount()` helper to the ledger demo app. It must return 0.0
on an empty ledger and the mean amount otherwise.
