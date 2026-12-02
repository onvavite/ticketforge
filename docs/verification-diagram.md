# Verification diagram

Every stage verifies the previous stage's output before the pipeline moves on. Verification is not a final step — it happens at every stage.

```mermaid
flowchart TD
    T["🎫 Ticket (GitHub issue)"] --> I["1. Intake\nparse + acceptance criteria"]
    I --> V1{"✓ Verify:\ncriteria testable?"}
    V1 -- "no" --> NC["NEEDS-CLARIFICATION\ncomment + stop"]
    V1 -- "yes" --> INV["2. Investigate\nCodebase Wisdom"]
    INV --> V2{"✓ Verify:\nall touched files mapped?"}
    V2 -- "no" --> INV
    V2 -- "yes" --> P["3. Plan\nfiles, tests, risks"]
    P --> V3{"✓ Verify:\nevery criterion → a test?"}
    V3 -- "no" --> P
    V3 -- "yes" --> IMP["4. Implement\nminimal edits"]
    IMP --> V4{"✓ Verify:\ndiff matches plan?"}
    V4 -- "no" --> IMP
    V4 -- "yes" --> TG["5. Testgen\nnew tests + full suite"]
    TG --> V5{"✓ Verify:\nnew tests pass,\nsuite green?"}
    V5 -- "no" --> IMP
    V5 -- "yes" --> R["6. Review\nlocal + Qodo"]
    R --> V6{"✓ Verify:\nfindings have severity\n+ file:line + fix?"}
    V6 -- "no" --> R
    V6 -- "yes" --> G["7. Quality gate\ncompute verdict"]
    G --> V7{"✓ Gate:\nvalid High/Medium open,\ntests failing,\nor coverage < 0.80?"}
    V7 -- "yes → FAIL" --> RES["9. Resolve loop\nfix → re-test → re-review"]
    RES --> G
    V7 -- "no → PASS" --> PR["8. PR\nticket + plan +\nevidence + gate"]
    PR --> V8{"✓ Verify:\nCI green +\ngate PASS +\napproval label?"}
    V8 -- "no" --> RES
    V8 -- "yes" --> M["10. Merge\nsquash, link ticket"]
    M --> MON["11. Monitor\nsynthetic checks"]
    MON --> V9{"✓ Verify:\nmain healthy?"}
    V9 -- "no" --> ALERT["Open issue\n+ pause area"]
    V9 -- "yes" --> DONE["✅ Done\n+ evidence archived"]

    style V1 fill:#fff3cd,stroke:#b58900
    style V2 fill:#fff3cd,stroke:#b58900
    style V3 fill:#fff3cd,stroke:#b58900
    style V4 fill:#fff3cd,stroke:#b58900
    style V5 fill:#fff3cd,stroke:#b58900
    style V6 fill:#fff3cd,stroke:#b58900
    style V7 fill:#f8d7da,stroke:#a00
    style V8 fill:#f8d7da,stroke:#a00
    style V9 fill:#fff3cd,stroke:#b58900
    style DONE fill:#d4edda,stroke:#0a0
    style NC fill:#f8d7da,stroke:#a00
```

## Reading the diagram

- **Yellow diamonds (V1–V6, V9)** — stage-local verification: each stage checks the previous stage's artifact before proceeding. A failed check loops back to the stage that produced the bad artifact.
- **Red diamonds (V7, V8)** — hard gates: the quality gate and the merge conditions. A failure here never proceeds — it goes to the resolver loop.
- **Green (Done)** — reached only after the merge *and* a healthy synthetic check. Evidence for the whole run is archived under `evidence/runs/<run-id>/`.

## Gate rules (recap)

| Condition | Verdict |
| --- | --- |
| Any valid High or Medium finding open | FAIL — resolver loop |
| Tests failing | FAIL — fix, never delete tests |
| Coverage below 0.80 | FAIL — add tests |
| Only Low findings open | PASS — Lows reported in PR body |
| No open findings, tests green, coverage ≥ 0.80 | PASS |

A refused gate exits 3. The verdict is written to `gate-verdict.json`.
