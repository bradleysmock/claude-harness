# Requirements

**Ticket**: 0089
**Title**: Local-only ticket storage and migration to and from committed

## Functional Requirements

1. `.harness/local.toml` must only be able to tighten the mode to `local`; the mode a clone last used must be recorded, and a resolved mode that differs without a migration, or removing the override while local tickets exist, must fail.
2. In `local` mode the harness must never send ticket documents to a remote (files, ledger ref, PR body, review comments, changelog); titles, slugs, and lead-approved learnings are the stated exceptions.
3. Before every harness push, every commit in the pushed range must be checked for ticket paths, flat or nested, blocking on a hit or a git error; only migration removals are exempt.
4. Local tickets, archives included, must live under `.tickets/local/`, never tracked in any mode, excluded through `.git/info/exclude`, and verified ignored before every claim and write.
5. Approval must record canonical digests as a control record; build and delivery must halt when it is absent, unreadable, or mismatched; `/refine` must clear it.
6. Numbers must be the next after both the local ledger and the fetched shared ledger (0088 FR-10 governs a failed fetch); the local ledger ref must be outside `refs/heads`, never pushed, and updated by compare-and-swap.
7. `ticket.py migrate-storage --to MODE` must default to a dry run (stating every clone needs this version) and require `--apply`; it refuses in-flight, dirty, or unrecognized files (rechecked after the marker is set) and a `main` that differs from its remote.
8. A project-wide run must set a shared-ledger marker blocking claim and reopen, resumable by its owner; a confirmed `--recover` from any clone must roll forward when the migration commit is on the remote and back otherwise, stating what a lost clone held.
9. Migration must copy delivered, cancelled, and abandoned tickets byte for byte with every file and merge ledger events, verify against the pushed destination before removing any source, undo its own commit on a rejected push, and be re-runnable.
10. Migration must refuse duplicate numbers unless `--leave-colliding` moves them to a read-only `.tickets/local/archive/`; every refusal and move must be logged (number, paths, action) and listed to the lead.
11. Leaving `local` must require confirmation that states other clones' local tickets are not copied; `--import-local` must let each such clone add them later under the same rules.
12. A project-wide switch must record a new mode epoch, which other clones must adopt automatically when the tracked epoch matches the ledger's (updating excludes and last-used mode, keeping local tickets); `--this-clone` into or out of the override must hold the local lock and never write marker or epoch or remove shared state.
13. `/init` must ask for the mode and warn that local files are lost with the clone and numbers are invisible to others.
14. The autopilot watcher must work in `local` mode, dispatching a ticket once per approval digest and never when approval is absent, unreadable, or mismatched.

## Non-Functional Requirements

1. Existing `committed` projects must see no behavior change.
2. Neither selection nor migration of `local` is possible until its readers, hooks, and leak tests pass.

## Test Strategy

| Type        | Rationale |
|-------------|-----------|
| Unit        | Precedence, migration plan |
| Integration | Temp repos with bare remote, flat and nested, two clones |
| Contract    | The 0088 backend suite |

## Acceptance Criteria

- Cancelled and abandoned tickets survive the round trip.
- After `/problem` to `/deliver` with `--pr`, the bare remote holds no ticket path, document text, or local ledger ref.
- Committed to local to committed yields byte-identical ticket files and the same numbers.
- A refine marker halts single and batch delivery in `local` mode.

## Open Questions

None. Lead decisions (2026-11-28): migration only with no tickets in flight; the watcher runs in `local` mode; the FR-2 exceptions are accepted; clashing numbers are never renumbered, and are logged and surfaced.
