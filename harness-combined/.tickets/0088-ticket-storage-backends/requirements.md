# Requirements

**Ticket**: 0088
**Title**: Ticket storage interface with the committed backend

## Functional Requirements

1. The mode must come from `.harness.toml` in the main checkout; absent means `committed`, and any value without a complete backend must fail.
2. Every reader and writer of ticket artifacts (commands, flows, hooks, gates, delivery preflights, dependency checks, reports) must use one storage interface; a read error must block and differ from absent.
3. The CLI must provide `ticket-dir`, `publish`, and `fetch`, replacing hardcoded ticket paths and ticket git commands in documents.
4. The `committed` backend must keep today's layout, commits, pushes, archives, sidecars, markers, and approval check.
5. `publish` must report a rejected push and be safe to re-run; `fetch` must refuse to overwrite uncommitted ticket edits.
6. Hooks that run standalone must read tickets without network access.
7. The interface must expose control operations (status, markers, approval, dependencies, verdicts) separately from documents, so a backend can keep them outside user-editable text.

## Non-Functional Requirements

1. Existing `committed` projects must see no behavior change, on flat and nested layouts.
2. Backends are added without editing command or flow documents, except setup and migration.

## Test Strategy

| Type        | Rationale |
|-------------|-----------|
| Integration | Characterization tests in temp repos with a bare remote, written before rewiring |
| Contract    | One backend suite that later backends must pass |
| Content     | Documents use the CLI |

## Acceptance Criteria

- The existing suite and the characterization tests pass unchanged after rewiring.
- No command or flow document holds a literal ticket path, branch-ref ticket read, or ticket git command.
- A refine marker halts delivery.

## Open Questions

None.
