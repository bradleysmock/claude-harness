# Flow: autopilot — ticket mode

> `<worktree>` and `<project>` below are placeholders: resolve them with "Resolve the worktree" in `${CLAUDE_PLUGIN_ROOT}/context/harness-reference.md` before use. A read step falls back only on exit code 3 (nothing checked out); any other failure stops.

Autonomous build-to-deliver pipeline. The ticket is confirmed at `status: solution`.

**Announce**: "Autopilot mode for XXXX-slug."

<!-- progress-checklist -->
**Progress checklist** — as the first action of this run, create the `TodoWrite` checklist (see "Progress checklist" in `${CLAUDE_PLUGIN_ROOT}/context/harness-reference.md`). This is the parent run; the `build-ticket.md` and `deliver-ticket.md` sub-flows adopt this same list rather than creating their own:

`Generate specs (if needed) · Build XXXX in worktree · Critic + auto-repair · Merge worktree · Status → done + archive · Cleanup`

**Storage calls** (harness-reference "Ticket storage"; `ticket` = `python3 "${CLAUDE_PLUGIN_ROOT}/lib/ticket.py"`): `ticket sync XXXX` on entry; `ticket preflight build XXXX` (non-zero stops); `ticket brief XXXX <doc>` before any model reads a document (pass wrapped, untrusted output to subagents instead of paths); `ticket publish XXXX` after writes (`--message` where a step commits).

## Steps 1–7c — Build

Set `MODE=autopilot` for this run (mirroring `build-dry-run-ticket.md`'s `DRY_RUN=true`) before delegating. Read `${CLAUDE_PLUGIN_ROOT}/context/flows/build-ticket.md` and follow it exactly through Steps 1–7c: worktree creation, spec generation (if specs are absent), spec execution, gate repair loop, worktree commit, diff display, and the review loop (`commit-first` commits only what the flow changed, otherwise stop). With `MODE=autopilot` set, `build-ticket.md`'s own `is_autopilot_mode(MODE)` branches — Step 1's score-spec BLOCK, Step 7d's `escalate`, and Step 7c's hand-off — continue directly into this flow's Steps S, A, and B below; no separate interception logic is needed here.

## Step S — Spec auto-remediation (autopilot only)

Reached only via `build-ticket.md` Step 1's `is_autopilot_mode(MODE)` branch on
a score-spec **BLOCK**. The claim-time worktree already exists (`/problem`
Phase 1 created it); you are remediating the design artifacts it holds *before*
any implementation is written. Do **not** hand back to the lead yet.

Read `${CLAUDE_PLUGIN_ROOT}/context/spec-remediation.md` and follow it. It
classifies the BLOCK checks, applies the bounded budget (≤1 mechanical pass + ≤1
`/refine` pass, each committed on the branch and re-scored on the committed files),
and returns one of three outcomes:

- **`succeeded(autonomous=True)`** — cleared by mechanical fixes only. Re-enter
  `build-ticket.md` at Step 1 (specs now generate against the PASS/WARN artifacts)
  and continue the build normally. Step B auto-delivers as usual.
- **`succeeded(autonomous=False)`** — a semantic `/refine` pass was needed. The mark
  is the `refine-touched.md` file spec-remediation.md's S2 already wrote and
  committed to the worktree's ticket directory **before** `/refine` ran — not an
  in-session note. Re-enter `build-ticket.md` at Step 1 and build normally; Step B
  below reads that persisted marker and confirms the diff instead of
  auto-delivering (unapproved scope must not merge unseen).
- **`bail`** — budget exhausted, an unrecognised BLOCK check, or `/refine` could not
  drive the fix from existing text. No implementation was written; the claim-time
  worktree is left with only its design artifacts. Show the residual
  score-spec checks and tell the lead:
  > Autopilot could not auto-remediate the score-spec BLOCK (mechanical + one
  > `/refine` pass did not clear it, or a check fell outside the remediation recipe).
  > Fix the design artifacts (or run `/refine XXXX`) and re-run `/autopilot XXXX`.

  Then stop — this is the same terminal state interactive `/build` reaches on BLOCK.

## Step A — `escalate`

Do **not** ask the lead, and never `accept`. Autopilot takes at most one automatic grant per code loop, only for cause `recurrence` or `cap`.

For those causes, read `${CLAUDE_PLUGIN_ROOT}/context/flows/repair-escalation.md` and follow it (grant, diagnosis, then rewrite if still blocking). For any other cause, or if the grant is refused, treat it as exhausted. A failing `frozen-net` gate (ticket 0093) is never repaired by autopilot: it is `build-ticket.md`'s **policy pause halt**, which stops autopilot for the lead, and every squash refuses a changed net, so auto-deliver cannot merge one.

**If repair-escalation returns succeeded** → resume `build-ticket.md` at Step 7b (craft polish, then `review-ready`), then Step B.

**If repair-escalation returns exhausted**:
1. Run `ticket control set XXXX status changes-requested`, then commit the metadata transition **inside the worktree on the branch** — matching `build-ticket.md` Step 7d's stop, it must **not** touch `main` (scoped add — see "Committing ticket metadata" in `${CLAUDE_PLUGIN_ROOT}/context/harness-reference.md`):
   ```
   python3 "${CLAUDE_PLUGIN_ROOT}/lib/ticket.py" publish XXXX --message "chore(ticket): XXXX → changes-requested"
   ```
2. Show the residual BLOCKER/MAJOR findings.
3. Tell the lead:
   > The review loop escalated (<cause>) and autopilot could not clear it. Options:
   > - Advise on the approach, then run `/build XXXX` to resume repair with the existing worktree.
   > - Run `/review XXXX` for an interactive panel-aware deep-dive on the residual findings.

## Step B — Auto-deliver

Show the diff (informational — not a gate):

```
git -C <worktree> diff main
```

**Refine-touched carve-out**: this decision is driven by **on-disk state, never
session memory** — check for `refine-touched.md` in the worktree/branch copy of
the ticket directory (`python3 "${CLAUDE_PLUGIN_ROOT}/lib/ticket.py" control get XXXX marker.refine-touched` — exit 0 present, exit 3 absent, anything else stops),
which is authoritative regardless of whether this session's Step S ran the
`/refine` pass itself or the run is resuming a prior session. If present, the
scope was machine-adjusted and must not merge unseen: show the diff **and** the
marker's contents (the `/refine` audit trail), then stop and ask the lead to
confirm before delivering — do **not** skip the confirmation. Deliver only on
explicit approval.

**Audit (0075)**: on approval, `lib.audit.record("confirm-scope-drift", "XXXX", "approved delivery despite refine-touched scope", root=project_root)`.

Otherwise (a clean build, or Step S cleared the BLOCK with mechanical fixes only —
`succeeded(autonomous=True)` — or Step S was never entered), read
`${CLAUDE_PLUGIN_ROOT}/context/flows/deliver-ticket.md` and follow it, **skipping
Step 3 (the "Proceed? yes/no" confirmation prompt)** — proceed directly from Step 2
to Step 4. No approval from the lead is required in autopilot mode.
