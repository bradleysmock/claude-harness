---
description: "Discovery only — map seams, rank risk, mine and grade oracles, elicit where weak, and write an assessment report for a path. Never writes tests or freezes a net."
argument-hint: "<path>"
---

# Assess — `$ARGUMENTS`

Discovery for `$ARGUMENTS`: what the code depends on, where the risk is, and how well its intended behaviour is known. It writes analysis artifacts and one assessment report; it **never** runs `infra`, `characterize`, `unit-tests`, `contract-tests`, `mutation-gate` or `freeze-net.sh`, and never writes a test.

Formats are in `${CLAUDE_PLUGIN_ROOT}/docs/ARTIFACTS.md`. Scripts run as `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/<script>"` from the project root (`${CLAUDE_PROJECT_DIR:-$PWD}`). Prerequisites: Python 3.10+ and PyYAML. `<slug>` is the path in module form with `/` → `__` (`_root` for `.`); `write` prints the report paths, so never derive them yourself.

Run in order. After every step that writes an artifact, run the validator named; **any non-zero exit stops assess** and reports the violation lines — fix the artifact through its producing step, never by hand-editing around the check.

1. `/test-harness:seam-map $ARGUMENTS` — validates `seam-maps/<slug>.md` itself before its sign-off → **pause for human seam sign-off.**
2. `/test-harness:risk-rank` on the project root → `validate_artifact.py risk-backlog .test-harness/risk-backlog.md`, then `assess_report.py weak $ARGUMENTS` as a check only (its list is not used yet): it recomputes every seam cost from the seam maps and stops on a mismatch, printing the expected value.
3. `/test-harness:harvest $ARGUMENTS`, then `/test-harness:oracle-extract $ARGUMENTS` (which runs `assess_report.py merge`) → `validate_artifact.py oracle-ledger .test-harness/oracle-ledger.yaml`.
4. `assess_report.py weak $ARGUMENTS` — prints the in-scope Wave 1/2 modules with weak oracle coverage, one per line. Only when it prints at least one module: `/test-harness:elicit --target $ARGUMENTS <exactly those modules>` → **pause for the human's answers** → `validate_artifact.py oracle-ledger .test-harness/oracle-ledger.yaml` again. When it prints nothing, skip elicitation.
5. `assess_report.py write $ARGUMENTS` — prints the two report paths it wrote → `validate_artifact.py assessment <each printed path>`.

Report the paths of the two report files and the weak modules, if any. Do not run two `assess` runs on one project at the same time: the ledger has a single writer.
