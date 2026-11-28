
> `<worktree>` and `<project>` below are placeholders: resolve them with "Resolve the worktree" in `${CLAUDE_PLUGIN_ROOT}/context/harness-reference.md` before use. A read step falls back only on exit code 3 (nothing checked out); any other failure stops.
>
> `<ticket-dir>` is the ticket's working directory, and `ticket <verb>` means `python3 "${CLAUDE_PLUGIN_ROOT}/lib/ticket.py" <verb>`: see "Ticket storage" in `${CLAUDE_PLUGIN_ROOT}/context/harness-reference.md`.

Reopen a terminal ticket onto a fresh branch forked from `main` HEAD and set its status to `solution`. Eligible tickets are those with a terminal event on the `harness-tickets` ledger — `delivered`, `cancelled`, or `abandoned`. The ticket dir is restored from its archive: `main`'s `completed/` entry for a **delivered** ticket, or the `harness-tickets` `cancelled/`/`abandoned/XXXX-<slug>/` archive for a **cancelled/abandoned** one.

## Ticket Resolution

If a ticket number is provided as an argument, resolve it from the `harness-tickets` ledger's `claim` events. Confirm it carries a terminal event (`delivered`/`cancelled`/`abandoned`) and no later `reopened`/`claim` re-activation. If it has no terminal event it is still in-flight — tell the lead it is not archived and stop. Otherwise list all tickets whose latest ledger event is terminal; if exactly one, use it, else list them and require the lead to choose.

## Steps

1. **Read the archived `status.md`** for the resolved ticket (`ticket brief XXXX status.md` for a delivered ticket, else the `harness-tickets` archive). Extract:
   - `status` — must be `done`, `cancelled`, or `abandoned`. If it is any other value, tell the lead and stop.
   - `ticket` — the four-digit number
   - `slug` — the full `XXXX-<slug>` directory name

2. **Check for partial-reopen state.**
   Run `python3 "${CLAUDE_PLUGIN_ROOT}/lib/ticket.py" worktree path XXXX-<slug>`. Exit 3 means there is none — continue. If it prints a path, warn the lead:
   ```
   Warning: <worktree> already exists. Partial-reopen state detected.
   The existing worktree is treated as authoritative. Verify its contents and run /build XXXX to resume.
   ```
   Stop — do not overwrite. The helper also refuses when the local branch `ticket/XXXX-<slug>` still exists.

3. **Confirm with the lead** before proceeding:
   ```
   Ready to reopen ticket XXXX onto a fresh branch from main HEAD:
     new worktree for ticket/XXXX-<slug>, forked from main
     restore the ticket dir from its archive (main's completed/, or harness-tickets)
     status.md → solution   (committed on the branch, then pushed)
     append {"event":"reopened","number":XXXX} to the harness-tickets ledger
   Re-run /build XXXX before resuming work. Proceed? (yes/no)
   ```
   Stop if the lead says no.

4. **Reopen via the helper** — one transaction. It forks `ticket/XXXX-<slug>` from `main` HEAD into a worktree, restores the ticket dir from its archive (`main`'s `completed/` for a delivered ticket via `git rm -r --cached` + `git add`, else the `harness-tickets` archive), sets `status: solution` on the branch, pushes it (replacing a delivered ticket's stale remote branch only under `--force-with-lease`; a rejected push reopens nothing and is reported), and appends a `reopened` ledger event:
   ```
   python3 "${CLAUDE_PLUGIN_ROOT}/lib/ticket.py" reopen XXXX --push
   ```
   `main` keeps the delivered `completed/XXXX-<slug>/` archive until the next `/deliver` squash; reopening never touches `main`.

5. **Audit record (ticket 0075).** `lib.audit.record("reopen", "XXXX", "lead-confirmed reopen", root=project_root)`.

6. **Report completion.**
   Confirm the ticket dir is restored at `<ticket-dir>/` with `status: solution` on the fresh branch. Remind the lead:
   - Run `/build XXXX` before resuming implementation — existing specs may be stale; `/build` resumes this worktree.
   - The next `/deliver` squashes the reopened work into a **further** commit on `main`.
