# Requirements

**Ticket**: 0090
**Title**: GitHub Issues ticket storage and its migrations

## Functional Requirements

1. In `github` mode each ticket must be one issue with no ticket files committed or pushed; every artifact file has a named destination and an unknown file must be an error.
2. The host and `owner/name` must be recorded in settings and a control record and passed on every call; a mismatch must block.
3. Publish must write a shared manifest per document (comment IDs, chunk count, canonical digest); missing, extra, duplicate, or mismatched chunks must block.
4. Only the ledger-bound issue must be read; content matching the manifest digest is trusted, and any other content must have a write-permitted author and a lead-confirmed `adopt` showing the diff.
5. Status, approval, markers, dependencies, verdicts, bindings, and manifests must be control records updated by compare-and-set, with delete support; preflights must block on a failed fetch or missing record.
6. Build and delivery must halt unless freshly fetched, filtered content matches the approval digest.
7. Publish must be resumable and stop on remote change; fetch must refuse to overwrite unpublished edits and show remote changes before a build consumes them.
8. Fetched documents must reach model briefs marked as quoted, untrusted data.
9. The mode epoch must be checked strictly before every `gh` mutation and control write.
10. A `gh` failure must fail the operation and never change mode; creates must first search paginated list results for a hidden marker, and multiple matches must block.
11. Migration must support `github` to and from the other modes under the 0089 rules.
12. Setup and migration into `github` must both check visibility (unknown fails) and require explicit confirmation for a public repository; the watcher must refuse `github`.

## Non-Functional Requirements

1. `gh` runs with argument lists, bodies on stdin, timeouts, and pagination.
2. Existing `committed` and `local` projects must see no behavior change.
3. Neither selection nor migration of `github` is possible until its readers, hooks, and trust tests pass.

## Test Strategy

| Type        | Rationale |
|-------------|-----------|
| Unit        | Codec, trust filter, transport |
| Integration | Temp repos, bare remote, two clones, fake `gh` built from captured real responses |
| Contract    | The 0088 backend suite |

## Acceptance Criteria

- `/problem` to `/deliver` completes in `github` mode and no pushed ref holds a ticket file.
- Content from a read-only user never appears in a fetched ticket.
- Committed to github to committed preserves every number and file, modulo newline normalization.
- A refine marker halts delivery.

## Open Questions

- You chose "the issue is the ticket, including number"; this design keeps ledger numbers. Confirm. Titles, owner email, and control records (including gate findings) are then pushed on `harness-tickets`.
- Confirm: editing an issue on GitHub requires `adopt` before the harness uses the change.
