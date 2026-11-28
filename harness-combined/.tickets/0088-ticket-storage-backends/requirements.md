# Requirements

**Ticket**: 0088
**Title**: Selectable ticket storage (local, committed, GitHub Issues) with migration

## Functional Requirements

1. The mode must come from `.harness.toml` in the main checkout (absent means `committed`); `.harness/local.toml` must only be able to tighten it to `local`; unknown values or a previously recorded mode with no setting must fail.
2. Every reader and writer of ticket artifacts (commands, flows, hooks, gates, delivery preflights, dependency checks, reports) must use one storage interface; a read error must block and differ from absent.
3. The CLI must provide `ticket-dir`, `publish`, and `fetch`, replacing hardcoded ticket paths and ticket git commands in documents.
4. In `local` mode the harness must never send ticket-document content to a remote: no ticket files, ledger ref, PR body, or review comment; delivery must refuse a branch whose history contains ticket paths.
5. In `github` mode each ticket must be one issue (status label, `problem.md` in the body, other documents in marked, chunked comments) with no ticket files committed.
6. In `github` mode every call must name the repository recorded at setup, and only content from the issue number bound in the ledger, authored by users with write permission, must be read; a failed permission check must block.
7. Status, branch, approval, refine markers, dependencies, and gate verdicts must be authoritative in harness state, never taken from issue text or labels.
8. Publish must be resumable and stop on remote change; fetch must refuse to overwrite unpublished edits and must show remote changes before a build consumes them.
9. A `gh` or API failure must fail the operation, record the pending remote action for idempotent retry, and never fall back to another mode.
10. Ticket numbers must stay ledger-allocated; `local` mode must use a separate local ref seeded from the shared ledger.
11. `ticket.py migrate-storage --to MODE` must default to a dry run, require `--apply`, and refuse while any ticket is in flight or ticket files are dirty.
12. Migration must copy delivered and cancelled tickets, verify each digest before removing a source, switch the setting last, be re-runnable, and refuse on duplicate numbers when leaving `local`.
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
- Committed to github to committed preserves every ticket number and document, modulo newline normalization.
- A refine marker halts delivery in all three modes.

## Open Questions

- You chose "the issue is the ticket, including number"; this design keeps ledger numbers. Confirm. GitHub mode then still pushes titles and owner email on `harness-tickets`.
- Confirm: migration only with no tickets in flight, and no watcher outside `committed`.
- Should this be split into three tickets (interface, local plus migration, GitHub)? Recommended.
