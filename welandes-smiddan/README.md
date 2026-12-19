# Welandes Smiððan

Weland's smithy: code-harness's polyglot gates, failure memory, worktree helpers and review panels, as a plugin of its own. Phase 1 is the scaffold: the copied machinery runs on its own state and never reads or writes code-harness's.

## What it provides

- MCP server `weland` (`bin/weland-server`) with seven tools: `gate_run_on_dir`, `gate_run_red_check`, `repair_run`, `artifact`, `memory`, `context_fetch` and `doctor`.
- `/weland-gate [directory]`: run every gate on a directory and print the verdict and findings.
- `/weland-doctor`: check that the gate tools are installed.

Install from the marketplace like code-harness: `/plugin install welandes-smiddan@bradleysmock-plugins`. The server builds its own virtualenv on first launch; set `WELAND_PYTHON` to choose the interpreter that builds it.

## Where Weland keeps its state

Everything is under `.weland/` in the project, named in one module, `lib/weland_paths.py`: `config.toml` (team settings), `local.toml` (per machine), `_standards.md` and `_thresholds.yaml` (gate overrides and coverage floors), `memory.db`, `results/`, `results.sarif`, `gate-logs/`, `test-baselines/` and `validators/`. Worktrees go under `.weland-worktrees/` on `weland/` branches, and the ledger branch is `weland-ledger`. `WELAND_ALLOW_MISSING_SECRETS_SCANNER=1` lets the secrets gate pass without a scanner. Weland reads none of code-harness's files, and its tests prove it (`tests/test_isolation.py`).

## Copies of code-harness files

Weland copies code-harness modules instead of importing them, so a code-harness change cannot change Weland's gates. `copied.toml` records, for each copy, the source path, the git blob it was copied from and the copy's own sha256; `copied/patches/<file>.patch` is each copy's intended difference from its source. `tools/drift.py` keeps them honest:

- `python3 tools/drift.py check` lists every difference (`SOURCE_CHANGED`, `SOURCE_MISSING`, `SOURCE_ADDED`, `LOCAL_EDIT`, `PATCH_STALE`, `MISSING`, `UNRECORDED`, `BASELINE_UNRESOLVABLE`); `tests/test_drift.py` requires it to print nothing.
- `python3 tools/drift.py import <source>[=<dest>]...` copies files from the source's committed version.
- `python3 tools/drift.py record <dest>...` re-baselines a copy after a deliberate change, regenerating its patch.

An upstream change to a copied file therefore fails Weland's drift test until it is synced (`import`, then re-apply the patch) or recorded.

## Tests

The two plugins' suites run separately: run `pytest` from `welandes-smiddan/` for Weland and from `code-harness/` for code-harness. Weland's `tests/conftest.py` puts only this plugin's root on `sys.path`.

### Included code-harness tests

- `test_0009_gate_timeout_config.py`
- `test_0009_gate_timeout_suites.py`
- `test_0009_server_timeout_config.py`
- `test_0017_detect_stacks.py`
- `test_0017_gate_config.py`
- `test_0017_gate_runner_polyglot.py`
- `test_0017_models.py`
- `test_0017_override_wiring.py`
- `test_0017_polyglot_findings.py`
- `test_0025_sast_gate.py`
- `test_0029_secrets_gate.py`
- `test_0029_secrets_gate_integration.py`
- `test_0031_pr_comments.py`
- `test_0036_parallel_gate.py`
- `test_0040_repair_integrity.py`
- `test_0041_ts_baseline_delta.py`
- `test_0046_gate_config_modernization.py`
- `test_0047_unsupported_stack_server.py`
- `test_0052_memory_resolution.py`
- `test_0062_critic_reconciler.py`
- `test_0062_finding_key.py`
- `test_0062_reconciliation_integration.py`
- `test_0065_gate_run_red_check.py`
- `test_0067_incremental_brief_integration.py`
- `test_0067_incremental_scope.py`
- `test_0072_bandit_parse.py`
- `test_0077_external_gates_config.py`
- `test_0077_external_gates_integration.py`
- `test_0083_typed_helpers.py`
- `test_0091_report.py`
- `test_0093_frozen_net.py`
- `test_coverage_gate.py`
- `test_dep_audit.py`
- `test_dep_audit_wiring.py`
- `test_doctor.py`
- `test_external_gates.py`
- `test_gate_output_parsers.py`
- `test_gate_runner_polyglot.py`
- `test_memory_forward_injection.py`
- `test_policy.py`
- `test_red_gate.py`
- `test_regression_baseline_multilang.py`
- `test_sarif.py`
- `test_spec_remediate.py`
- `test_spec_remediation_flow.py`

### Excluded code-harness tests

- `test_0030_selective_gate_skipping.py`: reads code-harness's commands/gate.md, which Weland does not copy (Weland owns commands/weland-gate.md)
- `test_0042_persist_critic_findings.py`: reads code-harness's context/flows/ and skills/ ticket-workflow documents, which Weland does not copy
- `test_0051_checkpoint_invalidation.py`: tests the checkpoint tool, which FR-4 removes, and reads context/flows/
- `test_0058_severity_single_source.py`: reads code-harness's harness-reference.md, critic-brief.md, agents/ and context/flows/, which Weland does not copy
- `test_0095_parallel_test_gate.py`: reads code-harness's requirements.txt, bin/harness-server and context/harness-reference.md; Weland's launcher and requirements are its own
