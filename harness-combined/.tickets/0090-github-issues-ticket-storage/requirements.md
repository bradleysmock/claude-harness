# Requirements

**Ticket**: 0090
**Title**: GitHub Issues ticket storage and its migrations

## Functional Requirements

1. In `github` mode each ticket must be one issue (status label, `problem.md` in the body, other documents in marked, chunked comments) with no ticket files committed.
2. Every call must name the repository recorded at setup, and only content from the ledger-bound issue, authored by users with write permission, must be read; a failed permission check, or a known document rejected by this filter, must block.
3. Status, branch, approval (with document digests), markers, dependencies, and verdicts must live in shared harness control records, never issue text or labels; preflights must block on a failed fetch or missing record.
4. Build and delivery must halt on digest mismatch.
5. Publish must be resumable and stop on remote change; fetch must refuse to overwrite unpublished edits and must show remote changes before a build consumes them.
6. A `gh` or API failure must fail the operation and never change mode; every create must first look up a deterministic hidden marker so retries after lost responses do not duplicate.
7. Migration must support `github` to and from `local` and `committed` under the 0089 rules; files with no issue or control mapping must block it.
8. `/init` must offer `github` and warn on a public repository, and the autopilot watcher must refuse `github` mode.

## Non-Functional Requirements

1. `gh` runs with argument lists, bodies on stdin, timeouts, and pagination.
2. Existing `committed` and `local` projects must see no behavior change.
3. `github` must not be selectable until its readers, hooks, and trust tests pass.

## Test Strategy

| Type        | Rationale |
|-------------|-----------|
| Unit        | Codec, author filter, transport |
| Integration | Temp repos with bare remote and two clones; fake `gh` |
| Contract    | The 0088 backend suite |

## Acceptance Criteria

- A comment from a user without write permission never appears in a fetched ticket.
- Committed to github to committed preserves every ticket number and file, modulo newline normalization.
- A refine marker halts delivery in `github` mode.

## Open Questions

- You chose "the issue is the ticket, including number"; this design keeps ledger numbers. Confirm. This mode then still pushes titles and owner email on `harness-tickets`.
