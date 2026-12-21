# Welandes Smiððan

Weland's smithy: code-harness's polyglot gates, failure memory, worktree helpers and review panels, as a plugin of its own. Phase 1 is the scaffold: the copied machinery runs on its own state and never reads or writes code-harness's. Phase 2 adds the run ledger: findings, decisions, slices and checks, and the rules that mark work stale when what it rests on changes.

## What it provides

- MCP server `weland` (`bin/weland-server`) with eleven tools: `gate_run_on_dir`, `gate_run_red_check`, `repair_run`, `artifact`, `memory`, `context_fetch`, `doctor`, and the ledger's `ledger_research`, `ledger_design`, `ledger_build` and `ledger_read`.
- `/weland-gate [directory]`: run every gate on a directory and print the verdict and findings.
- `/weland-doctor`: check that the gate tools are installed.

Install from the marketplace like code-harness: `/plugin install welandes-smiddan@bradleysmock-plugins`. The server builds its own virtualenv on first launch; set `WELAND_PYTHON` to choose the interpreter that builds it.

## Where Weland keeps its state

Everything is under `.weland/` in the project, named in one module, `lib/weland_paths.py`: `config.toml` (team settings), `local.toml` (per machine), `_standards.md` and `_thresholds.yaml` (gate overrides and coverage floors), `memory.db`, `results/`, `results.sarif`, `gate-logs/`, `test-baselines/` and `validators/`. Worktrees go under `.weland-worktrees/` on `weland/` branches, and the ledger branch is `weland-ledger`. `WELAND_ALLOW_MISSING_SECRETS_SCANNER=1` lets the secrets gate pass without a scanner. Weland reads none of code-harness's files, and its tests prove it (`tests/test_isolation.py`).

## The run ledger

Each run has one append-only ledger, `.weland/runs/<run-id>/ledger.jsonl` (`<run-id>` matches `^[a-z0-9][a-z0-9-]{0,62}$`). Every line is the canonical JSON of one event (`seq`, `prev`, `hash`, `at`, `actor`, `op`, `id`, `data`, `result`, `cause`), chained by sha256; the state of every entry is the replay of the file. Python is the only writer and the only judge (`lib/ledger.py`): it validates each op, assigns every id (`F`, `D`, `A`, `S`, `C`, `E`), and appends the op's line together with every line the rules derive from it.

Entries: checks `C` (`failing|passing`, pinned at `init` as argv commands), findings `F` (`live|corrected|retracted`), decisions `D` with assumptions `A` (`proposed|settled|approved|stale|overturned`), slices `S` (`building|green|stale|reverted`) and events `E` (approvals, vetoes, escalations, resolutions).

| Op | Actor | Effect |
|---|---|---|
| `finding.add`, `finding.correct`, `finding.retract` | research, build, lead | a finding the lead changed last stays the lead's |
| `decision.propose` (with `id`: revise), `decision.settle`, `decision.overturn`, `assumption.check` | design | |
| `slice.add`, `slice.revert` | build | |
| `decision.approve`, `decision.veto`, `escalation.resolve` | lead (CLI only) | |
| `check.result`, `slice.gate` | python (in-process only) | `record_check_result`, `record_slice_gate` |

The rules:

1. Correcting or retracting a finding marks every proposed, settled or approved decision citing it `stale`, then every building or green slice implementing one of them. An overturn, a veto or a false assumption stales the decision's slices, and a false assumption stales its decision.
2. A stale decision leaves `stale` only through a revision. A passing gate turns a slice green only when every decision it implements is settled or approved (approved, when it needs approval); otherwise the gate line records the refused transition.
3. A decision settles only when no assumption is unchecked and no cited finding is retracted; an approval names exactly the unchecked assumptions it accepts.
4. A slice needs settled or approved decisions (approved, for hard or once-approved decisions).
5. More than `max_flips` overturns and vetoes of a decision, or more than `max_corrections` lane corrections of a finding, since its last resolution open an escalation; until the lead resolves it, lane ops on that entry, citing it or on its slices return `ESCALATED`.

Lanes write through the MCP tools `ledger_research`, `ledger_design` and `ledger_build`, one per lane with its actor fixed, each taking the run's lane token; `ledger_read` takes any lane's token and pages entries by `since_seq`, `limit` and `max_bytes` (a page never splits the entries one line changed, so it can pass `limit`: the checks pinned at `init` all share seq 0, and a resolution touches three entries; `max_bytes` counts UTF-8 bytes). In a view, `entry` is the entry's kind and an event keeps its own `kind` (approval, veto, escalation, resolution); `compact` drops the text fields and keeps Python's (ids, states, verdicts). The lead uses the CLI:

```
python3 lib/ledger.py init --project-root R --run ID --data '{"checks": [{"covers": "...", "command": ["pytest", "-q"]}]}'
python3 lib/ledger.py show --project-root R --run ID
python3 lib/ledger.py decision.approve --project-root R --run ID --data '{"id": "D1", "assumptions_accepted": ["A1"]}'
```

`init` prints the three lane tokens once; genesis stores only their sha256. Budgets come from `[ledger]` in `.weland/config.toml` and are pinned in genesis: `max_flips` (2), `max_entries` (5000), `lane_reserve` (200, kept for lead and python ops), `max_corrections` (3), `max_rejections` (1000). A decision counts its flips over its life (`flips`) and since its last resolution (`flips_since`, which rule 5 compares with `max_flips`). Errors are `{"error", "detail", "rule"?}` with codes `INVALID`, `NOT_FOUND`, `CORRUPT`, `REFUSED`, `ESCALATED`, `FORBIDDEN_ACTOR` and `BUSY`; the CLI exits 0 ok, 1 `REFUSED`/`ESCALATED`, 2 usage or `INVALID`, 3 `CORRUPT`, 4 `NOT_FOUND`, 5 `BUSY`. A file-system failure (a full disk, a permission error) is `INVALID` with the detail `ledger I/O error (<errno>)` and no path; the full error goes to the log. Refused lane calls are logged, without tokens or data, to `rejections.jsonl` beside the ledger, outside the chain, up to `max_rejections` (then `rejections_capped: true`); `BUSY` is not logged.

Trust limits:

- The hash chain is tamper-evidence, not authentication: an edit that does not re-chain, or that drops, adds or changes a derived line, makes every read and write `CORRUPT`, but a legal line forged and re-chained by someone with write access is accepted.
- Lanes are kept apart only when each lane's agent is granted exactly one ledger write tool. A process with Bash can run the lead CLI or import the Python ops; hooks that stop that are phase 3–5 work.
- Rule 3 checks that a holding assumption cites a finding, not that the finding supports it.
- Check commands are trusted only as far as whoever ran `init`; `init` and `show` print them.
- The orchestrator holds every lane token; tokens land in its session transcript and never expire. Each lane passes its token as a tool argument, so it also lands in that lane's transcript, in hook `tool_input` and in any tool-call telemetry; a token written into a text field stays in the chain for good (removing it makes the ledger `CORRUPT`). A lost or leaked token, or an exhausted budget, means a new run.
- Lane-written text reaches whoever runs `show` or `ledger_read`, including the lead; both name the model-written fields in `untrusted`. If the lead is a model with Bash and the tokens, that text sits beside them, so `decision.approve`, `decision.veto` and `escalation.resolve` are human checks only when a human runs the CLI.
- `init`'s folder checks assume no other process rewrites `.weland/` while a ledger call runs: a symlink swapped in between a check and the next step is not caught (closing that needs directory-relative opens).
- Paths in `files` and `source.ref` are model text, checked only as strings; whatever later uses them must contain them in the project.
- `project_root` can name a copy of the ledger; phase 5 must pin an approved head outside the file.
- The server's gate tools still block its event loop; the ledger tools do not (they run in a worker thread with a 2 s lock deadline, so a cancelled call can still commit: read with `since_seq` before retrying).
- `FORBIDDEN_ACTOR` refusals are logged too, so a caller without a token can fill the rejection log up to its cap.

Torn tail: a write that fails is truncated back before the error returns, but a crash mid-write can leave a last line without its newline, and the ledger then reads as `CORRUPT` at that line. Recover by removing the torn bytes after the last newline (the chain verifies everything before it); a torn last rejection record is skipped.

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
- `test_0098_baseline.py`
- `test_0098_gates.py`
- `test_0098_policy.py`
- `test_0098_server.py`
- `test_0098_trusted_root.py`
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
