# Solution

**Ticket**: 0090
**Title**: GitHub Issues ticket storage and its migrations

## Approach

Add a `github` backend on the 0088 interface: documents in the issue, control state in harness-owned records, files as a cache. Extend the 0089 migration framework to it.

## Components

| Component | Responsibility |
|-----------|----------------|
| `lib/storage/gh.py` | Transport with explicit repository |
| `lib/storage/codec.py` | Issue body and comment encoding, chunking, hidden markers |
| `lib/storage/trust.py` | Author write-permission filter |
| `lib/storage/github.py` | Composition; cache in the gitignored main project dir; closed issue is the archive |
| `lib/storage/migrate.py` | `github` pairs |
| `init.md`, `autopilot_watch.py` | Offer, warning, refusal |

## GitHub trust and sync
- Issue: `problem`, `requirements`, `solution`, `critic-findings`. Control records (`control/` on the shared ledger branch): `status.md`, gate findings, spec coverage, markers. Other files block migration.
- Per-document digests live in `.harness/`; newlines normalized; "remote equals intended" counts as done; creates are looked up by hidden marker, filtered by author.
- Fetched text is wrapped as quoted data in briefs. A residual check-then-write race is documented.

## Tech Choices

| Choice | Rationale |
|--------|-----------|
| `gh` with explicit repo | Handles auth; never guesses a fork or upstream |
| Ledger numbers | Issue numbers share a sequence with PRs and could collide |
| Control records on the ledger branch | Issue text and labels are editable by others |

## Test Plan

| Requirement | Test Type   | Scenario(s) |
|-------------|-------------|-------------|
| FR-1 | Integration | Lifecycle, cancel, abandon, reopen; size limit chunking |
| FR-2 | Unit | Wrong repo, unbound issue, read-only author, lookup failure |
| FR-3 | Integration | Edited label changes nothing; second clone delivery; failed fetch and lost record block |
| FR-4 | Integration | Edited document after approval halts |
| FR-5 | Integration | Partial publish retry; dirty fetch refusal; remote change shown |
| FR-6 | Integration | Fake applies create then fails; retry does not duplicate; mode unchanged |
| FR-7 | Integration | Four directions, full file set; unmapped file blocks |
| FR-8 | Integration | Setup choice, public warning, watcher refusal |
| NFR-1 | Unit | Argument list, stdin, timeout, second page |
| NFR-2 | Integration | Existing suite green |
| NFR-3 | Unit | `github` rejected until backend registered complete |

## Tradeoffs

- **Chose a file cache over rewriting flows because**: gates and validators already work on files.
- **Accepting risk of**: issue history stays on GitHub after migrating away.

## Risks

- Depends on 0089 (migration framework, digests) and 0088 (interface).
- A fake `gh` can drift from the real one; run one manual smoke test on a scratch repository before release.
- Standalone hooks need the network-free read path from 0088.

## Implementation Order

1. Transport, codec, trust with fake `gh`.
2. Backend and shared control records, passing the contract suite.
3. Migrations to and from `github`.
4. Make `github` selectable: setup, warning, watcher refusal, documentation.
