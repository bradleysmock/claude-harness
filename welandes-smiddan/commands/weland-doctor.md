---
description: "Check that the gate tools Weland needs are installed for this project."
argument-hint: "[project directory, default: the project root]"
---

# Weland doctor — `$ARGUMENTS`

Call the `weland` MCP server's `doctor` tool with `project_root` set to `$ARGUMENTS`, or to the project root (`${CLAUDE_PROJECT_DIR:-$PWD}`) when no argument is given.

- On `{"output": ..., "any_missing": ...}`: print `output` exactly as returned, then one line: `All gate tools found.` when `any_missing` is false, otherwise `Some gate tools are missing; install them before running /weland-gate.`
- On `{"error": ...}`: print the error and stop.

Do not install anything, and do not read or write any file yourself: the tool's report is the answer.
