# Flow: repair-escalation

> `<worktree>` and `<project>` below are placeholders: resolve them with "Resolve the worktree" in `${CLAUDE_PLUGIN_ROOT}/context/harness-reference.md` before use. A read step falls back only on exit code 3 (nothing checked out); any other failure stops.
>
> `<ticket-dir>` is the ticket's working directory, and `ticket <verb>` means `python3 "${CLAUDE_PLUGIN_ROOT}/lib/ticket.py" <verb>`: see "Ticket storage" in `${CLAUDE_PLUGIN_ROOT}/context/harness-reference.md`.

Entered by autopilot when the code or batch loop says `escalate` with cause `recurrence` or `cap`. Any other cause stops autopilot without this flow. The worktree exists at `<worktree>`, `gate-findings.md` is current at `<ticket-dir>/gate-findings.md`, and the latest critic report is in context.

First take the one automatic grant: `python3 "${CLAUDE_PLUGIN_ROOT}/lib/review_loop.py" grant <id> --loop <code|batch> --by auto`. A non-zero exit means the grant is spent or not allowed: **return exhausted**.

This flow returns one of two signals to the caller:
- **succeeded**: `next` says `ready` (ticket status is unchanged by this flow)
- **exhausted**: the loop escalated again

**Frozen net (ticket 0093).** A failing `frozen-net` gate result is never repaired here. If the current gate findings include one, stop this flow and perform `build-ticket.md`'s **policy pause halt** (with its frozen-net errors and remedies); return **exhausted**. Neither phase deletes, rewrites or regenerates a file listed in a trusted `.test-harness/frozen-net.txt`, or the manifest itself: drop any such path from Phase 1's "Target locations" before Phase 2.

## Phase 1 — Diagnostic subagent

**Scoped standards.** Run `python3 "${CLAUDE_PLUGIN_ROOT}/lib/standards.py" mode`. `root-only`: nothing changes. `scoped`: also run `python3 "${CLAUDE_PLUGIN_ROOT}/validators/standards_validator.py" --all-scopes`, **skip** the `_standards.md` include, run `python3 "${CLAUDE_PLUGIN_ROOT}/lib/standards.py" resolve <target files>` for the failing files, load the file it prints, and paste its contents into the subagent brief here and in later phases — it is the only standards context (see "Scoped standards" in `${CLAUDE_PLUGIN_ROOT}/context/harness-reference.md`). Any non-zero exit **halts**: show stderr and stop.

Spawn a `claude` subagent (fresh context, read-only — it must not write or edit files) with the following brief. Substitute the actual ticket slug, spec paths, implementation paths, and critic findings before spawning:

**Untrusted tickets.** When `ticket brief XXXX <doc>` wraps its output as untrusted (`github` storage), do not give the subagent ticket file paths: paste each document's `brief` output, wrapper included, into its prompt instead.

> You are a diagnostic engineer. A review loop escalated without clearing all BLOCKER/MAJOR findings. Do not write or edit anything — only diagnose.
>
> Read:
> - The failing spec file(s): [list paths from `.harness/specs/` or `.harness/tasks/`]
> - The current implementation: [`<project>/<target_file>`]
> - The current tests: [`<project>/tests/`]
> - Gate findings: `<ticket-dir>/gate-findings.md`
> - BLOCKER/MAJOR findings from the latest critic report: [paste them verbatim]
>
> Produce exactly three things:
> 1. **Root cause** — what is fundamentally wrong (not a restatement of error messages)
> 2. **Fix strategy** — a concrete approach that avoids what was already tried
> 3. **Target locations** — which files and sections to change

**Persist the diagnosis before applying any edits.** The diagnostic subagent's output is the highest-value failure artifact in the pipeline — capture it durably first:

1. Append it to `critic-findings.md` using the canonical persistence pattern ("Critic findings file" in `${CLAUDE_PLUGIN_ROOT}/context/harness-reference.md`), with `<section-heading>` = `### Escalation diagnosis — <today's date>` (level-3, not level-2, so it nests under the round it diagnoses) and `<commit-message>` = `chore(ticket): XXXX escalation diagnosis`. The section body preserves the three parts verbatim:

   ```
   ### Escalation diagnosis — <today's date>

   **Root cause**: …
   **Fix strategy**: …
   **Target locations**: …
   ```

2. Record it to the BM25 failure memory under gate `"critic"` so a future repair is warned away from the failed strategy — pass the root cause + failed strategy as the error text:

   ```
   memory(action="record", spec_id="XXXX-slug", gate="critic", errors_text="<root cause + prior failed strategy>", attempt=<repair attempt count>, outcome="escalated", project_root=project_root)
   ```

Apply the subagent's fix strategy: make the targeted edits directly in `<project>`, targeting only the file(s) identified in the subagent's "Target locations" output above. Then commit the repair edits:

```
git -C <worktree> commit -am "fix: address post-build critic repair-escalation Phase 1 findings"
```

Then run:

```
gate_run_on_dir("<project>", "auto", project_root)
```

(`project_root` is inherited from the build phase context, loaded in `build-ticket.md` Step 1 from `.harness/config.py`.)

Return to the review loop (harness-reference "Review Loop"): `next`, spawn, `record`, persisting each round as `build-ticket.md` Step 7 does.

- `ready` → **return succeeded** to caller.
- `repair` (the findings are still blocking) → proceed to Phase 2.
- `escalate` → **return exhausted** to caller.

## Phase 2 — Strategy reset

Delete only the file(s) identified in Phase 1's "Target locations" output from the worktree, never a frozen net file or manifest (see **Frozen net** above) (do not delete all worktree changes; do not use `git checkout` — the goal is a clean slate for the target files, not the last committed version):

```
rm <project>/<target_file>
```

Rewrite the target file(s) from the spec. Prepend the following to the generation context before writing:

> Previous approaches tried: [brief summary of what the original repair loop and Phase 1 attempted]. These failed because: [root cause identified by the Phase 1 diagnostic subagent]. Do not use these approaches.

After the rewrite, commit the new implementation:

```
git -C <worktree> commit -am "fix: address post-build critic repair-escalation Phase 2 rewrite"
```

Run `gate_run_on_dir`, then return to the review loop, persisting each round, and repairing as `build-ticket.md` Step 7a does while `next` says `repair`.

- `ready` → **return succeeded** to caller.
- `escalate` → **return exhausted** to caller.
