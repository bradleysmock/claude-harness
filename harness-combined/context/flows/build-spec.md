# Flow: build — spec mode (standalone)

Generate and validate code in a temp dir; store the result as an artifact. No worktree, no commit. Run `/deliver <run-id>` to write to the project when done.

Read `.harness/config.py` if it exists to get `LANGUAGE`, `PROJECT_ROOT`, and `MAX_REPAIR_ATTEMPTS` (defaults: python, `.`, 3).

<!-- progress-checklist -->
**Progress checklist** — as the first action, create the `TodoWrite` checklist (see "Progress checklist" in `${CLAUDE_PLUGIN_ROOT}/context/harness-reference.md`):

`Generate spec (if needed) · Run gate engine · Produce artifact`

## Step 0 — Detect spec, task, or free-form description

**Standards gate (fail-closed).** Before any spec generation or `_standards.md` context load, if `.tickets/_standards.md` exists, validate it first:

```
python3 "${CLAUDE_PLUGIN_ROOT}/validators/standards_validator.py" .tickets/_standards.md
```

A non-zero exit **halts** the build — show the validator's stderr (the missing or stubbed sections) and stop; do not generate or gate any code until `.tickets/_standards.md` is filled in. This call runs **before** any `_standards.md` context load, so stub content never enters context on a failing run.

**Scoped standards.** Run `python3 "${CLAUDE_PLUGIN_ROOT}/lib/standards.py" mode`. `root-only`: nothing changes. `scoped`: also run `python3 "${CLAUDE_PLUGIN_ROOT}/validators/standards_validator.py" --all-scopes`, **skip** the `_standards.md` include, run `python3 "${CLAUDE_PLUGIN_ROOT}/lib/standards.py" resolve <target_file>` for the spec's `target_file` before generating (use `--all` while only generating the spec) and load the file it prints — it is the only standards context (see "Scoped standards" in `${CLAUDE_PLUGIN_ROOT}/context/harness-reference.md`). Any non-zero exit **halts**: show stderr and stop.

Decide by what `$ARGUMENTS` is and whether a file matches:

- **Existing spec file** — `.harness/specs/$ARGUMENTS.py` exists → **spec path** (below).
- **Existing task file** — `.harness/tasks/$ARGUMENTS.py` exists → **task path** (below).
- **Bare id, no match** — `$ARGUMENTS` is a single token (no whitespace) and no file matches → **stop**. Tell the user no spec/task named `$ARGUMENTS` exists, and they can pass a description or check the id. Do **not** treat a bare token as a description — this guards against a typo'd id silently triggering a full codebase exploration.
- **Free-form description** — `$ARGUMENTS` contains whitespace (e.g. `add bulk-export endpoint`) → generate the spec inline first: perform the full `${CLAUDE_PLUGIN_ROOT}/context/flows/write-spec-spec.md` procedure (explore the codebase, write the spec or task DAG to `.harness/specs/` / `.harness/tasks/`). Announce the generated id(s), then continue on the spec or task path below using that id.

## Spec path

**Load:**
- `spec_load("$ARGUMENTS", project_root)`
- `context_fetch(reference_files, target_file, project_root)`

**Proactive gotchas (before generating).** Query failure memory for *resolved* past
failures in this spec's area, so the first attempt pre-empts them:

```
memory(action="gotchas", target_file=spec.target_file, description=spec.description, language=language, project_root=project_root)
```

If the returned block is non-empty, prepend it to the generation context as a hard
"avoid these known failure modes (and apply their known fixes)" note. If empty,
generate normally. This is additive to — not a replacement for — the reactive
`memory(action="retrieve", ...)` call in the repair loop below.

**Generate** implementation and tests in fenced code blocks.

**Gate + repair loop:**
- `gate_run(implementation, tests, language, project_root)`

If fail: save via `artifact(action="save", ...)` → run_id. Then repeat up to `MAX_REPAIR_ATTEMPTS`:
1. `memory(action="retrieve", errors_text=errors_text, gate=gate, project_root=project_root)`
2. Generate unified diff → `repair_run(run_id, diff, language, project_root)`
3. If `{"fallback": "rewrite"}`: full rewrite → `gate_run`

On pass: `memory(action="record", ..., outcome="passed", target_file=spec.target_file)`, `artifact(action="save", ..., outcome="passed")`. Tell the user: run `/deliver <run-id>`. Threading `target_file` is what makes this record retrievable proactively (via `action="gotchas"`) for future builds in the same area — not only via the legacy error-keyed `retrieve`.

On exhaustion: `artifact(action="escalate", run_id=run_id, project_root=project_root)`, `memory(action="record", ..., outcome="escalated", target_file=spec.target_file)`. Tell the user: invoke the **debug** skill to investigate.

## Task path

Call `dag_load` and `checkpoint(action="read", ...)`. For each spec in each layer, run the spec path above in an isolated subagent. Call `checkpoint(action="write", ...)` after each pass. Report a layer-by-layer table on completion.
