---
description: "Oracle Stage 5 — turn the given weak/conflicted high-risk modules into a batched human review packet (confirm/deny/correct), then merge the answers into the ledger as authoritative claims."
argument-hint: "--target <assessed path> <module> [<module> ...]"
---

# Oracle · Elicitation packet — `$ARGUMENTS`

Arguments: `--target <path>` (the path being assessed) followed by the list of modules to elicit. Build packets for **exactly** the modules listed — never select, add or drop modules yourself; `assess` passes the list `assess_report.py weak` printed.

For each listed module, use the **generator** agent to produce a batched review packet — grouped by subsystem so the human stays in one context. For each unit present: the weak/conflicted mined claims, the specific ambiguity, and 2–4 concrete proposed assertions phrased as **yes / no / correct-it**. Lead with the highest-risk modules. Each decision must be answerable in under a minute without reading source.

Never ask "what should this do?" open-ended — review is far cheaper than authoring.

Write the packet to `.test-harness/elicitation-<target slug>.md` in format `packet/1` (`${CLAUDE_PLUGIN_ROOT}/docs/ARTIFACTS.md`):

- The first line is `<!-- test-harness-artifact: packet/1 -->`.
- Each item is a unique `## <item>` heading. Its first non-blank line is `Retires: <id>, <id>, ...`, listing the ledger ids an answer to that item is allowed to retire, or `Retires: none` when it retires nothing. The human sees exactly which claims a "no" retires.
- Group items under `#` headings only; never use `##` for anything but an item.

Run `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/validate_artifact.py" packet .test-harness/elicitation-<target slug>.md` and fix the packet until it exits 0. Then **pause for the human's answers.**

**Record:** stage each answer in `.test-harness/elicited/<target slug>.yaml`, format `claims/1` from `${CLAUDE_PLUGIN_ROOT}/docs/ARTIFACTS.md`, one claim per answer with **no id**, `status: elicited`, and `oracle: { source: "elicitation-<target slug>.md#<item>", independence: high, authority: high }`. `<item>` is the item heading's text copied exactly, not an anchor slug.

- A **"no"** or **"correct-it"** answer carries `supersedes: [<id>, ...]`, naming the claims it rejects. It may name only ids on that item's `Retires:` line; `merge` refuses any other.
- A "no" is recorded as a claim that the rejected behaviour does not hold only when the human confirms the opposite holds. Otherwise the answer is still one claim per answer: record the human's correction, or ask which behaviour holds.
- An **"unsure"** or **"doesn't matter"** answer records nothing.

Example, for an item `## handler: missing order id` with `Retires: oc-src__pay__api.py-0003`, where the human answered "no, it returns 422":

```yaml
  - unit: src/pay/api.py::handler
    kind: error
    statement: rejects a missing order id with 422
    oracle: {source: "elicitation-src__pay.md#handler: missing order id", independence: high, authority: high}
    status: elicited
    supersedes: [oc-src__pay__api.py-0003]
```

Then run:

1. `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/validate_artifact.py" claims .test-harness/elicited/<target slug>.yaml` — fix until it exits 0.
2. `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/assess_report.py" merge <target> --elicited .test-harness/elicited/<target slug>.yaml` — assigns the ids, adds the claims to the ledger and retires every claim an answer `supersedes`. Show the human its `retired:` and `still cited:` lines: a test that still cites a retired claim must be fixed in Phase 4. These claims are reusable by every test touching that behavior, so the human cost amortizes.
