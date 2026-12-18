---
description: "Drive one module end-to-end through the full pipeline (assess → P3 → P6), pausing at the human gates. Use this for the walking-skeleton pilot."
argument-hint: "<module path>  [kill_target]"
---

# Run module end-to-end — `$ARGUMENTS`

The first argument is the module path; the optional second is `kill_target`. Execute the pipeline in order, honoring every gate. This is the manual driver for a single-module pilot — no durable orchestrator required.

1. `/test-harness:assess <module path>` — pass the module path only. It maps seams (**pause for human seam sign-off**), ranks risk, mines oracles, elicits where coverage is weak (**pause for human answers**) and writes the assessment report.
2. `/test-harness:characterize <module path>` (freezes the net).
3. `/test-harness:unit-tests <module path>` → **pause for human oracle review (Q3).**
4. `/test-harness:contract-tests <module path>`.
5. `/test-harness:mutation-gate <module path> [kill_target]` — `kill_target` goes only here (loop to target or escalate).
6. `/test-harness:quality-audit <module path>`.

Record what each step costs (tokens, time, your review minutes), the oracle yield (fraction of assertions with an independent oracle), and the verifier catch-rate — this run is the calibration dataset, not just tested code. Stop and report if any hard gate halts (artifact validation, net red, unsourceable assertion, mutation non-convergence).
