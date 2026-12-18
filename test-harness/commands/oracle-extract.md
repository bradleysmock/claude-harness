---
description: "Oracle Stages 1-3 — extract normalized claims from harvested candidates, run the verifier independence gate, corroborate, and merge them into the oracle ledger."
argument-hint: "<module path>"
---

# Oracle · Extract + independence gate — `$ARGUMENTS`

Use the **generator** agent to convert the candidates in `.test-harness/oracle-candidates.yaml` for `$ARGUMENTS` into normalized claims in format `claims/1` from `${CLAUDE_PLUGIN_ROOT}/docs/ARTIFACTS.md`:

```yaml
format: claims/1
claims:
  - unit: <module>::<symbol>        # root-relative module form
    kind: precondition|postcondition|invariant|example|property|error
    statement: "<behavior in spec terms, NOT a paraphrase of the implementation>"
    oracle: { source: "<exact locator>", independence: high|medium|low, authority: high|medium|low }
    corroborated_by: [...]
    status: mined|conflicted|confirmed|unspecified
```

Claims carry **no id**: `assess_report.py merge` assigns every id (`oc-<module slug>-NNNN`) and is the only writer of the ledger. Never edit `.test-harness/oracle-ledger.yaml` directly.

Detect and emit property-oracle claims (round-trip, idempotence, inverse, conservation, differential) from the unit's role — these need no known output. Mark anything you cannot tie to intent as `unspecified`; do not invent a claim to fill a gap.

**Independence gate (V):** invoke the **verifier** to re-grade independence adversarially and REJECT any claim whose expected behavior could only be known by reading the code under test (golden output, code-restating comments, impl-inferred values, characterization tests). High-authority / low-independence items are reclassified as characterization, not correctness.

**Corroborate / resolve:** promote claims confirmed by multiple independent sources; escalate conflicts (a type vs. a consumer, a docstring vs. a bug-fix) to the human — these usually reveal a latent bug or a stale doc.

**Write and merge:** write the surviving claims for `$ARGUMENTS` to `.test-harness/mined/<slug>.yaml` (slug: module with `/` → `__`, `_root` for `.`), with `claims: []` when none survived. Every claim's unit must lie under `$ARGUMENTS`; a claim about a collaborator elsewhere belongs to that module's own `oracle-extract` run, and `merge` refuses a file holding one. Then run:

1. `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/validate_artifact.py" claims .test-harness/mined/<slug>.yaml` — fix every reported line until it exits 0.
2. `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/assess_report.py" merge $ARGUMENTS` — merges into `.test-harness/oracle-ledger.yaml`, keeping elicited and confirmed claims, ids and `cited_by`, and marking claims no longer mined as `superseded`. A non-zero exit leaves the ledger unchanged; report its lines.

A Phase 4 assertion is valid only if it cites a claim whose `independence` is not `low` and whose status is not `superseded` (`docs/ARTIFACTS.md`, Coverage).
