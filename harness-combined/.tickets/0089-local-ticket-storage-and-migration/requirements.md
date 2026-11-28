# Requirements

**Ticket**: 0089
**Title**: Local-only ticket storage and migration to and from committed

## Functional Requirements

1. `.harness/local.toml` must only be able to tighten the mode to `local`; the mode a clone last used must be recorded, and a resolved mode that differs without a migration, or removing the override while local tickets exist, must fail.
2. In `local` mode the harness must never send ticket documents to a remote (files, ledger ref, PR body, review comments, changelog); titles, slugs, and lead-approved learnings are the stated exceptions.
3. Before every harness push, every commit in the pushed range must be checked for ticket paths, flat or nested, blocking on a hit or a git error; only migration removals are exempt.
4. Local ticket directories must be excluded through `.git/info/exclude`, verified before every claim and ticket write.
5. Approval must record canonical digests as a control record; build and delivery must halt when it is absent, unreadable, or mismatched; `/refine` must clear it.
6. Numbers must be the next after both the local ledger and, when reachable, the fetched shared ledger; the local ledger ref must be outside `refs/heads`, never pushed, and updated by compare-and-swap.
7. `ticket.py migrate-storage --to MODE` must default to a dry run (stating every clone needs this version) and require `--apply`; it refuses in-flight, dirty, or unrecognized files.
8. A project-wide run must set a shared-ledger marker blocking claim and reopen, owned by that clone, resumable by it, and clearable by a confirmed command.
9. Migration must copy delivered, cancelled, and abandoned tickets byte for byte with every file, verify hashes before removing sources, merge ledger events, and be re-runnable.
10. Migration must refuse duplicate numbers unless `--leave-colliding` moves them to a read-only `.tickets/local-archive/` that every mode excludes.
11. Leaving `local` must require confirmation that states other clones' local tickets are not copied; `--import-local` must let each such clone add them later under the same rules.
12. A project-wide switch must record a new mode epoch; `--this-clone` into or out of the override must hold the local lock and never write marker or epoch or remove shared state.
13. `/init` must ask for the mode and warn that local files are lost with the clone and numbers are invisible to others; the watcher must refuse `local`.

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

- After `/problem` to `/deliver` with `--pr`, the bare remote holds no ticket path, document text, or local ledger ref.
- Committed to local to committed yields byte-identical ticket files and the same numbers.
- A refine marker halts single and batch delivery in `local` mode.

## Open Questions

- Confirm: migration only with no tickets in flight, no watcher in `local` mode, and the FR-2 exceptions.
- Local tickets whose numbers collide are refused or left local, never renumbered; confirm.
