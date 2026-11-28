# Solution

**Ticket**: 0088
**Title**: Selectable ticket storage (local, committed, GitHub Issues) with migration

## Approach

A directory of ticket files stays the working form and persistence becomes a backend. Control state stays in harness-owned records. Three slices, each making a mode selectable only when complete.

## Components

| Component | Responsibility |
|-----------|----------------|
| `lib/gitio.py` | Shared git and ledger primitives moved out of `ticket.py` to avoid an import cycle |
| `lib/storage/base.py` | `Protocol`: claim, import_ticket(number), ticket_dir, read, control get/set/delete, publish, fetch, list, close(outcome), reopen, remove; typed errors |
| `lib/storage/committed.py`, `local.py` | Today's behavior; local variant |
| `lib/storage/gh.py`, `codec.py`, `trust.py`, `github.py` | Transport, encoding, author permission, composition |
| `lib/storage/migrate.py` | Plan, claim lock, copy, verify, remove, switch; journal |
| `lib/ticket.py`, `commands/storage.md`, `init.md` | CLI, migration, setup |
| Hooks, gates, readers, flows | Interface only; git delivery stays outside the backend |

## Per-mode behavior
| Mode | Ticket dir | Git writes | Archive | Ledger |
|------|------------|-----------|---------|--------|
| committed | worktree | as today, sidecars and markers included | `completed/` on `main`; cancelled, abandoned on ledger branch | shared, pushed |
| local | main project dir, numbered dirs excluded | none | local `completed/`, `cancelled/`, `abandoned/` | `harness-tickets-local` |
| github | gitignored cache in main project dir | control records on ledger branch | closed issue | shared, pushed |
Only numbered ticket dirs, the three archives, and `local-archive/` (excluded in every mode) are excluded; standards, learnings, templates, and thresholds stay tracked.

## GitHub trust and sync
- Issue: `problem`, `requirements`, `solution`, `critic-findings`. Control records (`control/` on the ledger branch): `status.md`, gate findings, spec coverage, markers. Other files block migration.
- Per-document digests live in `.harness/`; newlines normalized; "remote equals intended" counts as done; creates are looked up by hidden marker, filtered by author.
- Fetched text is wrapped as quoted data in briefs. A residual check-then-write race is documented.

## Tech Choices

| Choice | Rationale |
|--------|-----------|
| `gh` with explicit repo | Handles auth; never guesses a fork or upstream |
| Ledger numbers | Issue numbers share a sequence with PRs and could collide |
| Quiesced migration | Removes branch-history leaks and concurrent-claim races |

## Test Plan

| Requirement | Test Type   | Scenario(s) |
|-------------|-------------|-------------|
| FR-1 | Unit | Precedence, vanished setting, override removed with local tickets |
| FR-2 | Integration | Characterization tests for committed; each reader per mode; read error blocks |
| FR-3 | Content | Reject literal ticket paths, branch-ref reads, ticket git commands |
| FR-4 | Integration | Remote inspected; hook never asks to push local ledger |
| FR-5 | Integration | Lifecycle, cancel, abandon; size limit chunking |
| FR-6 | Unit | Wrong repo, unbound issue, read-only author, lookup failure |
| FR-7 | Integration | Edited label changes nothing; second clone delivery; failed fetch, lost record, digest mismatch block |
| FR-8 | Integration | Partial publish retry; dirty fetch refusal |
| FR-9 | Integration | Fake applies create then fails; retry does not duplicate |
| FR-10 | Integration | Repo with remote: both ledger directions |
| FR-11 | Integration | Dry run; refusal clears marker; second clone claim and reopen blocked |
| FR-12 | Integration | Six directions, full file set, abandoned; archive never tracked or pushed; next number fresh |
| FR-13 | Unit | Missing flag; public warning |
| FR-14 | Integration | Setup choices; watcher refusal |
| FR-15 | Integration | Stale clone blocked; `--this-clone` leaves a second clone unaffected; failed fetch blocks |
| NFR-1 | Unit | Argument list, stdin, timeout, second page |
| NFR-2 | Integration | Existing suite green; batch delivery and autopilot docs unchanged in effect |
| NFR-3 | Unit | Unfinished mode rejected |

## Tradeoffs

- **Chose a file cache over rewriting flows because**: gates and validators already work on files.
- **Accepting risk of**: history already pushed stays on the remote; local files are lost with the clone (setup says so).
## Risks
- Depends on 0086 (resolver and settings); hooks that run standalone must use a network-free read path.
- Teammates with a local override cannot see each other's numbers; setup warns.
## Implementation Order
1. Slice A: characterization tests, `gitio`, interface, committed backend, all readers and documents rewired.
2. Slice B: local backend with its guards, then migration between committed and local.
3. Slice C: GitHub transport, codec, trust, backend with fake `gh`, then its migrations.
4. Setup choice and documentation as each slice completes.
