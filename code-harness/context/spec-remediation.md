# Spec auto-remediation procedure (Step S)

> `<worktree>` and `<project>` below are placeholders: resolve them with "Resolve the worktree" in `${CLAUDE_PLUGIN_ROOT}/context/harness-reference.md` before use. A read step falls back only on exit code 3 (nothing checked out); any other failure stops.
>
> `<ticket-dir>` is the ticket's working directory, and `ticket <verb>` means `python3 "${CLAUDE_PLUGIN_ROOT}/lib/ticket.py" <verb>`: see "Ticket storage" in `${CLAUDE_PLUGIN_ROOT}/context/harness-reference.md`.

Autopilot-only. This is the procedure `autopilot-ticket.md`'s **Step S** runs when
the score-spec gate in `build-ticket.md` Step 1 returns **BLOCK**. Interactive
`/build` and `/write-spec` never reach here — their BLOCK is the unchanged hard
stop. The hard stop is the fail-closed default; this procedure overrides it *only*
when reached from autopilot's Step S.

`score-spec.md` is the single source of truth for the check list — this file does
**not** re-enumerate the checks. The fixers and classifier live in
`${CLAUDE_PLUGIN_ROOT}/gates/spec_remediate.py` (pure, unit-tested, no I/O).

## Invariants

- **Worktree already exists.** Under branch-at-claim the claim-time worktree
  `<worktree>` was created at `/problem` Phase 1, so Step S remediates
  the design artifacts it holds *before* any implementation is written — it does not
  create anything. The worktree's `.tickets/` copies are authoritative per the
  **Ticket resolution** rule in `${CLAUDE_PLUGIN_ROOT}/context/harness-reference.md`.
- **Authoritative re-score on committed files.** After each pass the revised
  `requirements.md` / `solution.md` are committed **on the branch inside the
  worktree** (never to `main`), then `score-spec.md` is re-applied to those committed
  worktree files. The re-score — not the fixer — decides whether to continue (FR-7).
- **Structural only.** Mechanical fixers never author prose. The text being
  remediated is the same untrusted artifact text score-spec gates, so the gate
  must not score content written to pass it.
- **Fail closed.** Any BLOCK check the classifier does not recognise routes to the
  hard stop (FR-6). Drift in score-spec's check set bails rather than silently
  passing.
- **Budget.** ≤1 mechanical pass + ≤1 `/refine` pass ⇒ ≤2 re-scores total. Still
  BLOCK after the budget ⇒ hard-stop (FR-8).

## Procedure

Inputs: the score-spec report string from `build-ticket.md` Step 1, and the
ticket's `requirements.md` / `solution.md`.

### S0 — Classify

Call `classify(report)` from `gates/spec_remediate.py`. It buckets each **BLOCK**
check into `mechanical`, `semantic`, or `hard_stop`:

- **`hard_stop` non-empty** (an unrecognised BLOCK check) → **bail now** (go to
  "Hard-stop" below). Do not attempt any fix. This is the forward-compat guard.
- Otherwise proceed with the `mechanical` and `semantic` buckets.

### S1 — Mechanical pass (if `mechanical` non-empty)

Run **one** mechanical pass that fixes *all* mechanical BLOCKs at once:

```
new_req, new_sol, announcements = remediate_mechanical(requirements_text, solution_text)
```

- This applies imperative substitutions (`should`/`may`/`could` → `must`, one FR at
  a time, inline-code spans untouched — FR-4) and structural Test Plan edits
  (append an FR-keyed row whose scenario cell is a pointer to the requirement —
  `xref requirements.md FR-N`, no inlined prose, so the fix can never import a
  placeholder into the gated artifact; remove phantom rows — FR-3).
- **Announce every edit.** Print each line in `announcements` verbatim — one line
  per edit, for lead audit (NFR-1).
- Write `new_req` / `new_sol` back to the ticket's `requirements.md` /
  `solution.md`.
- **Commit on the branch inside the worktree** — never to `main` (scoped add — see
  "Committing ticket metadata" in `${CLAUDE_PLUGIN_ROOT}/context/harness-reference.md`):
  ```
  python3 "${CLAUDE_PLUGIN_ROOT}/lib/ticket.py" publish XXXX --message "chore(ticket): XXXX spec-remediate (mechanical)"
  ```
- **Re-score** the committed worktree files per `score-spec.md`. This is re-score #1.
  - **PASS/WARN** and no `semantic` checks were ever flagged → the ticket was
    cleared by mechanical fixes only. It stays **fully autonomous** (FR-9): return
    `succeeded(autonomous=True)` to Step S.
  - **PASS/WARN** but `semantic` checks remain in the new report → continue to S2.
  - **Still BLOCK** → re-classify the new report; if the only remaining BLOCKs are
    `semantic`, continue to S2; otherwise (mechanical still BLOCK, or a new
    `hard_stop`) **hard-stop** (the budget allows no second mechanical pass).

If `mechanical` was empty, skip S1 and go straight to S2.

### S2 — Refine pass (if `semantic` BLOCKs remain)

Semantic checks (`FR count`, `No placeholders`) need judgement.

**Write the marker before invoking `/refine`.** Before running `/refine`, write a
`refine-touched.md` marker for the ticket
(`python3 "${CLAUDE_PLUGIN_ROOT}/lib/ticket.py" control set XXXX marker.refine-touched "<today's date>: <checks>"`) naming
today's date and the semantic checks about to be fixed, then commit it on the
branch inside the worktree — a scoped add (never touching `main`), per
"Committing ticket metadata" in `${CLAUDE_PLUGIN_ROOT}/context/harness-reference.md`:

```
python3 "${CLAUDE_PLUGIN_ROOT}/lib/ticket.py" publish XXXX --message "chore(ticket): XXXX refine-touched marker"
```

If either the write or the commit fails, **bail now** (go to "Hard-stop" below) —
`/refine` must never run without a committed marker on the branch, so
machine-adjusted scope can never exist unmarked.

Only once the marker is committed, run **one** non-interactive `/refine` pass
(see `${CLAUDE_PLUGIN_ROOT}/commands/refine.md`, "Autopilot (non-interactive)
mode"):

- Single pass, fixing **only** the flagged checks, deriving content **only** from
  existing artifact text, surfacing no Open Questions / next-command prompts.
- If `/refine` reports it cannot drive the fix from existing text (e.g. an
  `FR count` BLOCK with no derivable FR), it **bails** — it must not fabricate
  net-new scope. Treat that as **hard-stop**.
- `/refine` commits the revised artifact on the branch inside the worktree itself.
- **Re-score** the committed worktree files. This is re-score #2 (budget exhausted).
  - **PASS/WARN** → return `succeeded(autonomous=False)` to Step S. A refine clear
    reached build but **must not auto-deliver** — Step B confirms the diff (FR-9).
    Best-effort: append the `/refine` commit's SHA to `refine-touched.md` in a
    follow-up commit — this only thickens the audit trail Step B shows; a failure
    to append does not change the outcome.
  - **Still BLOCK** → **hard-stop**.

### Hard-stop

Remediation could not clear the BLOCK within budget (or hit a `hard_stop` / an
undrivable refine). Return `bail` to Step S with the residual score-spec report.
No implementation was written; the claim-time worktree is left holding only its
design artifacts. Step S surfaces the residual checks to the lead and stops
— exactly the behavior interactive `/build` would have had on the original BLOCK.

## Design loop before returning

Any pass that edited an artifact sends the edit back through the design loop
(harness-reference "Review Loop", `<loop>` = `design`) before a `succeeded`
outcome is returned: run `next`; on `review`, spawn the critics, `record`, and run
`next` again. `ready` → return the outcome. A design `repair` or `escalate` stops
autopilot: return `bail` with the open findings. Autopilot takes no design grant
and never accepts.

## Outcomes returned to Step S

| Outcome                       | Meaning                                              | Step S next         |
|-------------------------------|------------------------------------------------------|---------------------|
| `succeeded(autonomous=True)`  | Cleared by mechanical fixes only.                    | Resume build; Step B auto-delivers. |
| `succeeded(autonomous=False)` | A `/refine` pass was needed to clear it.             | Resume build; Step B **confirms** (no silent merge). |
| `bail`                        | Budget exhausted, unrecognised check, or undrivable. | Hard-stop to the lead. |
