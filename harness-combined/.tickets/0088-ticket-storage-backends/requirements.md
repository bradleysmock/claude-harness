# Requirements

**Ticket**: 0088
**Title**: Selectable ticket storage (local, committed, GitHub Issues) with migration

## Functional Requirements

1. The mode must come from `.harness.toml` in the main checkout (absent means `committed`); `.harness/local.toml` must only be able to tighten it to `local`; unknown values, a vanished recorded mode, or removing the override while local tickets exist must fail.
2. Every reader and writer of ticket artifacts (commands, flows, hooks, gates, delivery preflights, dependency checks, reports) must use one storage interface; a read error must block and differ from absent.
3. The CLI must provide `ticket-dir`, `publish`, and `fetch`, replacing hardcoded ticket paths and ticket git commands in documents.
4. In `local` mode the harness must never send ticket documents to a remote (files, ledger ref, PR body, review comments, changelog), and delivery must refuse history containing ticket paths; titles, slugs, and lead-approved learnings are the stated exceptions.
5. In `github` mode each ticket must be one issue (status label, `problem.md` in the body, other documents in marked, chunked comments) with no ticket files committed.
6. In `github` mode every call must name the repository recorded at setup, and only content from the ledger-bound issue, authored by users with write permission, must be read; a failed permission check, or a known document rejected by this filter, must block.
7. Status, branch, approval (with document digests), markers, dependencies, and verdicts must live in harness control records, never issue text or labels; in `github` mode they are shared and preflights block on a failed fetch or missing record; build and delivery halt on digest mismatch.
8. Publish must be resumable and stop on remote change; fetch must refuse to overwrite unpublished edits and must show remote changes before a build consumes them.
9. A `gh` or API failure must fail the operation and never change mode; every create must first look up a deterministic hidden marker so retries after lost responses do not duplicate.
10. Ticket numbers must stay ledger-allocated; `local` mode must use a separate local ref seeded from the shared ledger.
11. `ticket.py migrate-storage --to MODE` must default to a dry run (stating every clone needs this version) and require `--apply`; a project-wide run sets a shared-ledger marker blocking claim and reopen, cleared on refusal or success, then refuses in-flight, dirty, or unrecognized files.
12. Migration must copy delivered, cancelled, and abandoned tickets with every file, verify before removing sources, merge local ledger events, refuse duplicate numbers unless `--leave-colliding` moves them to a read-only `.tickets/local-archive/` excluded in every mode, be re-runnable, and switch last.
13. Migration out of `local` must require a confirmation flag, and `github` setup must warn on a public repository.
14. `/init` must ask for the mode; the autopilot watcher must refuse non-`committed` modes.
15. A project-wide migration must record a mode epoch that claims and pushes fetch, failing on mismatch or failed fetch (except `local` tightening); `--this-clone` migration into or out of the local override must never write the marker or epoch or remove shared state.

## Non-Functional Requirements

1. `gh` runs with argument lists, bodies on stdin, timeouts, and pagination.
2. Existing `committed` projects must see no behavior change.
3. A mode must not be selectable until its readers, hooks, and leak tests pass.

## Test Strategy

| Type        | Rationale |
|-------------|-----------|
| Unit        | Codec, author filter, migration plan |
| Integration | Temp repos with bare remote, flat and nested; fake `gh` |
| Content     | Documents use the CLI |

## Acceptance Criteria

- After a `local` lifecycle including `--pr`, the bare remote holds no ticket path, document text, or `harness-tickets-local` ref.
- A comment from a user without write permission never appears in a fetched ticket.
- Committed to github to committed preserves every ticket number and file, modulo newline normalization.
- A refine marker halts delivery in all three modes.

## Open Questions

- You chose "the issue is the ticket, including number"; this design keeps ledger numbers. Confirm. GitHub mode then still pushes titles and owner email on `harness-tickets`.
- Confirm: migration only with no tickets in flight, no watcher outside `committed`, and the FR-4 exceptions.
- Local tickets whose numbers collide are refused or left local, never renumbered; confirm.
- Should this be split into three tickets (interface, local plus migration, GitHub)? Recommended.
