# Solution

**Ticket**: 0088
**Title**: Ticket storage interface with the committed backend

## Approach

A directory of ticket files stays the working form and persistence becomes a backend behind a `Protocol`. This ticket ships only the `committed` backend, rewires every reader, and changes no behavior.

## Components

| Component | Responsibility |
|-----------|----------------|
| `lib/gitio.py` | Shared git and ledger primitives moved out of `ticket.py` to avoid an import cycle |
| `lib/storage/base.py` | `Protocol`: claim, import_ticket(number), ticket_dir, read, control get/set/delete, publish, fetch, list, close(outcome), reopen, remove; typed errors |
| `lib/storage/committed.py` | Today's behavior: worktree files, `completed/` on `main`, cancelled and abandoned on the ledger branch, shared pushed ledger |
| `lib/settings.py` (from 0086) | `[tickets] storage` key |
| `lib/ticket.py` | `ticket-dir`, `publish`, `fetch` subcommands |
| Hooks, gates, readers, flows | Interface only; git delivery of code stays outside the backend |

## Tech Choices

| Choice | Rationale |
|--------|-----------|
| File directory as working form | Gates and validators already work on files |
| Contract test suite | Gives 0089 and 0090 a fixed bar |

## Test Plan

| Requirement | Test Type   | Scenario(s) |
|-------------|-------------|-------------|
| FR-1 | Unit | Absent, `committed`, unknown value |
| FR-2 | Integration | Each reader through the interface; read error blocks, absent differs |
| FR-3 | Content | Reject literal ticket paths, branch-ref reads, ticket git commands |
| FR-4 | Integration | Characterization: claim, design, deliver, cancel, abandon, reopen (including 0086 stale remote branch), batch delivery |
| FR-5 | Integration | Rejected push reported; retry; dirty fetch refused |
| FR-6 | Integration | Hooks run with the remote unreachable |
| FR-7 | Contract | Control set, get, delete map to today's files |
| NFR-1 | Integration | Flat and nested repos; autopilot watcher still dispatches |
| NFR-2 | Contract | A stub backend passes through the CLI without document edits |

## Tradeoffs

- **Chose a separate refactor ticket over shipping with a new mode because**: behavior preservation is checkable alone.
- **Accepting risk of**: an interface shaped before its second backend; 0089 and 0090 can extend it.

## Risks

- A missed reader. Mitigation: inventory by search before rewiring, enforced by the content test.
- Depends on 0086 (resolver and settings).

## Implementation Order

1. Inventory readers and writers; write characterization tests.
2. Extract `gitio`; add interface, contract suite, committed backend.
3. Add CLI subcommands.
4. Rewire hooks and gates, then readers, then command and flow documents.
