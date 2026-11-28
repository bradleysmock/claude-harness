# Solution

**Ticket**: 0088
**Title**: Selectable ticket storage (local, committed, GitHub Issues) with migration

## Approach

Keep the ticket directory of Markdown files as the working form in every mode, and make persistence a backend.
Committed mode wraps today's behavior; local mode keeps files at the main root; github mode treats that directory as a cache of an issue.
Numbers stay ledger-allocated, so switching modes never renames branches or `depends-on` references.

## Components

| Component | Responsibility |
|-----------|----------------|
| `lib/storage/base.py` | Interface: claim, ticket_dir, fetch, publish, list, finalize, reopen |
| `lib/storage/committed.py` | Existing git logic moved from `ticket.py` |
| `lib/storage/local.py` | Main-root dirs, unpushed ledger ref, exclude rules |
| `lib/storage/github.py` | `gh` adapter, body and comment encoding, digests, author filter |
| `lib/storage/migrate.py` | Plan, copy, verify, remove, switch; journal in `.harness/` |
| `lib/ticket.py` | CLI facade; new `ticket-dir`, `publish`, `fetch`, `migrate-storage` |
| `commands/storage.md` (new), `commands/init.md` | Migration and setup steps |
| Hooks, watcher, readers, flows | Use the interface |

## Tech Choices

| Choice | Rationale |
|--------|-----------|
| `gh` CLI | Handles auth; no token handling or new dependency |
| Ledger numbers kept | Issue numbers share a sequence with PRs and could collide with delivered tickets |
| Local ledger ref in `local` mode | Same numbering code, never pushed |
| Fake `gh` in tests | No network or real issues in the suite |

## Test Plan

| Requirement | Test Type   | Scenario(s) |
|-------------|-------------|-------------|
| FR-1 | Unit | Default and persisted mode; local override |
| FR-2 | Integration | Lifecycle run against each backend |
| FR-3 | Content | No literal ticket `git add` remains |
| FR-4 | Integration | Bare remote inspected after lifecycle |
| FR-5 | Unit | Encode and decode round-trip, size limit error |
| FR-6 | Unit | Foreign comment and unlabelled issue ignored |
| FR-7 | Integration | Remote edit between fetch and publish |
| FR-8 | Unit | Missing binary, auth error, HTTP failure |
| FR-9 | Unit | Id and `external_id` after claim |
| FR-10 | Integration | Rejected push leaves issue open |
| FR-11 | Integration | Dry run leaves repo and fake GitHub untouched |
| FR-12 | Integration | Kill mid-migration, re-run, compare |
| FR-13 | Unit | Refusal without the flag |
| FR-14 | Integration | Each reader per backend; watcher refusal |

## Tradeoffs

- **Chose a file cache over rewriting flows to read issues because**: gates, validators, and prose already work on files.
- **Chose to keep delivered history in place on migration because**: rewriting `main` is destructive.
- **Accepting risk of**: previously pushed ticket files remaining on the remote after moving to `local`.

## Risks

- Large ticket: deliver the interface with committed mode first, with the existing suite green, before new backends.
- Local files are not backed up and are lost with the clone; setup says so.
- Issue text is untrusted input to the model; author filtering limits who can write it, and it is treated as data.
- Teammates on different modes would diverge; the committed setting is authoritative and a local override warns.

## Implementation Order

1. Interface and committed backend as a pure refactor.
2. `ticket-dir` and `publish`; update documents.
3. Local backend.
4. GitHub backend with fake `gh`.
5. Migration command.
6. Setup step, readers, hooks, documentation.
