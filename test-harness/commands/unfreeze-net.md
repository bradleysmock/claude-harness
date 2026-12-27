---
description: "Lead only — remove files from the frozen characterization net and commit the reduced manifest on the base branch."
argument-hint: "<file> [<file> ...]"
disable-model-invocation: true
---

# Unfreeze — `$ARGUMENTS`

For the lead. Removes `$ARGUMENTS` from `.test-harness/frozen-net.txt` and commits the manifest alone:

`bash "${CLAUDE_PLUGIN_ROOT}/scripts/unfreeze-net.sh" $ARGUMENTS`

It runs only on the main checkout with `main` or `master` checked out, and refuses anywhere else. Later branches start from the reduced manifest, so no exemption is needed. This is a convention, not a boundary: an agent with a shell could run the script itself, so review of the branch diff remains the control.
