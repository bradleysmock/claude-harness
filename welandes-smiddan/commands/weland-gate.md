---
description: "Run Weland's gates (secrets, lint, types, tests, security and the advisory phases) on a directory and print the verdict and findings."
argument-hint: "[directory, default: the project root]"
---

# Weland gate — `$ARGUMENTS`

1. Resolve the directory: `$ARGUMENTS`, or the project root (`${CLAUDE_PROJECT_DIR:-$PWD}`) when no argument is given.
2. Call the `weland` MCP server's `gate_run_on_dir` tool with `directory` and `project_root` both set to that directory, `language` `"auto"` and `fail_fast` `false`, so every gate runs. Pass no `run_dir`, so no coverage sidecar is written. The secrets, SAST and dep-audit phases still write their sections of `gate-findings.md` into the directory, and gate logs go to `.weland/gate-logs/`.
3. Print the result to the terminal:
   - `"passed": true` → `PASS` and the language(s), then `findings_md` when present.
   - `"passed": false` → `FAIL`, then for each failing gate its name and every error as `<file>:<line> <code> <message>` (warnings after errors); print `findings_md` when present.
   - `"error"` or `"code": "CONFIG_ERROR"` → print it and stop.

The verdict is the tool's: never re-judge a gate, retry it, or explain a failure away. Weland's settings live in `.weland/config.toml` and `.weland/_standards.md`; neither is needed.
