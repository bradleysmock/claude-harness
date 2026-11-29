
> `<worktree>` and `<project>` below are placeholders: resolve them with "Resolve the worktree" in `${CLAUDE_PLUGIN_ROOT}/context/harness-reference.md` before use. A read step falls back only on exit code 3 (nothing checked out); any other failure stops.
>
> `<ticket-dir>` is the ticket's working directory, and `ticket <verb>` means `python3 "${CLAUDE_PLUGIN_ROOT}/lib/ticket.py" <verb>`: see "Ticket storage" in `${CLAUDE_PLUGIN_ROOT}/context/harness-reference.md`.

Run `$ARGUMENTS` through the full autonomous pipeline: spec generation (if needed), build-with-extended-repair, and auto-deliver on success.

Requires the ticket to be at `status: solution`. If not, stop and tell the lead to run `/problem XXXX` first.

## Mode selection — single vs. batch

Count the 4-digit ticket IDs in `$ARGUMENTS`:

- **One ID (or none)** → single-ticket mode. Resolve as in "Ticket Resolution" below, then follow `autopilot-ticket.md`.
- **Two or more IDs** → **batch mode**: build all of them into one integration worktree, test them together, and deliver in a single atomic push (one squashed commit per member). Confirm **every** named ticket is at `status: solution` (resolve each with `ticket ticket-dir <id>`; a completed ticket does not qualify). If any is not at `solution`, stop and list the offenders. Then announce "Autopilot batch mode for XXXX + YYYY + … (lead: XXXX-slug)", read `${CLAUDE_PLUGIN_ROOT}/context/flows/autopilot-batch.md` in full, and follow it. Do **not** read `autopilot-ticket.md` in this case.

## Ticket Resolution

If `$ARGUMENTS` begins with four digits, resolve it with `ticket ticket-dir <arg>` (see "Ticket storage" in `${CLAUDE_PLUGIN_ROOT}/context/harness-reference.md`; a completed ticket is a diagnostic fallback only — it will fail the `status: solution` check, giving a clear error rather than "not found"). Confirm the matched ticket is at `status: solution`. If the status is not `solution`, stop and tell the lead to run `/problem XXXX` first.

Read status via the **Ticket resolution** rule in `${CLAUDE_PLUGIN_ROOT}/context/harness-reference.md`: when a worktree `<worktree>` exists, its `.tickets/` copy of `status.md` is authoritative; the root copy shows only claim/terminal states, so a claimed-and-designed ticket reads `solution` only in the worktree.

If `$ARGUMENTS` is empty, take the tickets at `status: solution` from `ticket list-json` (not completed ones). If exactly one exists, use it. If multiple exist, list them and require the lead to specify one before proceeding.

If no ticket is found, stop and report.

State the resolved ticket in one sentence — "Autopilot mode for XXXX-slug" — then read `${CLAUDE_PLUGIN_ROOT}/context/flows/autopilot-ticket.md` in full and follow it. (This single-ticket path is unchanged; batch mode is handled above via `autopilot-batch.md`.)
