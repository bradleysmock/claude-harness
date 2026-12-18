---
description: "Oracle Stage 5 — turn the given weak/conflicted high-risk modules into a batched human review packet (confirm/deny/correct), then merge the answers into the ledger as authoritative claims."
argument-hint: "--target <assessed path> <module> [<module> ...]"
---

# Oracle · Elicitation packet — `$ARGUMENTS`

Arguments: `--target <path>` (the path being assessed) followed by the list of modules to elicit. Build packets for **exactly** the modules listed — never select, add or drop modules yourself; `assess` passes the list `assess_report.py weak` printed.

For each listed module, use the **generator** agent to produce a batched review packet — grouped by subsystem so the human stays in one context. For each unit present: the weak/conflicted mined claims, the specific ambiguity, and 2–4 concrete proposed assertions phrased as **yes / no / correct-it**. Lead with the highest-risk modules. Each decision must be answerable in under a minute without reading source.

Never ask "what should this do?" open-ended — review is far cheaper than authoring.

Write the packet to `.test-harness/elicitation-<target slug>.md` and **pause for the human's answers.**

**Record:** stage each answer in `.test-harness/elicited/<target slug>.yaml`, format `claims/1` from `${CLAUDE_PLUGIN_ROOT}/docs/ARTIFACTS.md`, one claim per answer with **no id**, `status: elicited`, and `oracle: { source: "elicitation-<target slug>.md#<item>", independence: high, authority: high }`. Then run:

1. `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/validate_artifact.py" claims .test-harness/elicited/<target slug>.yaml` — fix until it exits 0.
2. `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/assess_report.py" merge <target> --elicited .test-harness/elicited/<target slug>.yaml` — assigns the ids and adds the claims to the ledger. These claims are reusable by every test touching that behavior, so the human cost amortizes.
