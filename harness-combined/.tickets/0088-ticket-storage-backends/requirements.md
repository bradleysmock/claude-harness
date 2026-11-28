# Requirements

**Ticket**: 0088
**Title**: Selectable ticket storage (local, committed, GitHub Issues) with migration

## Functional Requirements

1. The mode must come from `.harness.toml` in the main checkout (absent means `committed`); `.harness/local.toml` must only be able to tighten it to `local`; unknown values or a previously recorded mode with no setting must fail.
2. Every reader and writer of ticket artifacts (commands, flows, hooks, gates, delivery preflights, dependency checks, reports) must use one storage interface; a read error must block and differ from absent.
3. The CLI must provide `ticket-dir`, `publish`, and `fetch`, replacing hardcoded ticket paths and ticket git commands in documents.
4. In `local` mode the harness must never send ticket documents to a remote (files, ledger ref, PR body, review comments, changelog), and delivery must refuse history containing ticket paths; titles, slugs, and lead-approved learnings are the stated exceptions.
5. In `github` mode each ticket must be one issue (status label, `problem.md` in the body, other documents in marked, chunked comments) with no ticket files committed.
6. In `github` mode every call must name the repository recorded at setup, and only content from the issue number bound in the ledger, authored by users with write permission, must be read; a failed permission check must block.
7. Status, branch, approval, markers, dependencies, and verdicts must live in harness control records (never issue text or labels), shared across clones in `github` mode; a missing record for a known ticket must block.
8. Publish must be resumable and stop on remote change; fetch must refuse to overwrite unpublished edits and must show remote changes before a build consumes them.
9. A `gh` or API failure must fail the operation and never change mode; every create must first look up a deterministic hidden marker so retries after lost responses do not duplicate.
10. Ticket numbers must stay ledger-allocated; `local` mode must use a separate local ref seeded from the shared ledger.
11. `ticket.py migrate-storage --to MODE` must default to a dry run, require `--apply`, refuse while tickets are in flight, dirty, or hold unrecognized files, and block claims from all clones through a shared-ledger marker.
12. Migration must copy delivered, cancelled, and abandoned tickets with every file, merge local ledger events into the shared ledger, verify before removing sources, switch the setting last, warn that teammates lose archived files, and be re-runnable.
13. Migration out of `local` must require a confirmation flag, and `github` setup must warn on a public repository.
14. `/init` must ask for the mode; the autopilot watcher must refuse non-`committed` modes.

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
- Should this be split into three tickets (interface, local plus migration, GitHub)? Recommended.
