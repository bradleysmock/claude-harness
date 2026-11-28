# Requirements

**Ticket**: 0089
**Title**: Local-only ticket storage and migration to and from committed

## Functional Requirements

1. `.harness/local.toml` must only be able to tighten the mode to `local`; a vanished recorded mode, or removing the override while local tickets exist, must fail.
2. In `local` mode the harness must never send ticket documents to a remote (files, ledger ref, PR body, review comments, changelog), and delivery must refuse history containing ticket paths; titles, slugs, and lead-approved learnings are the stated exceptions.
3. In `local` mode approval must record document digests; build and delivery must halt on mismatch.
4. Ticket numbers must stay ledger-allocated; `local` mode must use a separate local ref seeded from the shared ledger.
5. `ticket.py migrate-storage --to MODE` must default to a dry run (stating every clone needs this version) and require `--apply`; a project-wide run sets a shared-ledger marker blocking claim and reopen, cleared on refusal or success, then refuses in-flight, dirty, or unrecognized files.
6. Migration must copy delivered, cancelled, and abandoned tickets with every file, verify before removing sources, merge local ledger events, be re-runnable, and switch last.
7. Migration must refuse duplicate numbers unless `--leave-colliding` moves them to a read-only `.tickets/local-archive/` that every mode excludes.
8. Migration out of `local` must require a confirmation flag.
9. `/init` must ask for the mode, and the autopilot watcher must refuse `local` mode.
10. A project-wide migration must record a mode epoch that claims and pushes fetch, failing on mismatch or failed fetch (except `local` tightening); `--this-clone` migration into or out of the local override must never write the marker or epoch or remove shared state.

## Non-Functional Requirements

1. Existing `committed` projects must see no behavior change.
2. `local` must not be selectable until its readers, hooks, and leak tests pass.

## Test Strategy

| Type        | Rationale |
|-------------|-----------|
| Unit        | Precedence, migration plan |
| Integration | Temp repos with bare remote, flat and nested, two clones |
| Contract    | The 0088 backend suite |

## Acceptance Criteria

- After a `local` lifecycle including `--pr`, the bare remote holds no ticket path, document text, or `harness-tickets-local` ref.
- Committed to local to committed preserves every ticket number and file.
- A refine marker halts delivery in `local` mode.

## Open Questions

- Confirm: migration only with no tickets in flight, no watcher in `local` mode, and the FR-2 exceptions.
- Local tickets whose numbers collide are refused or left local, never renumbered; confirm.
