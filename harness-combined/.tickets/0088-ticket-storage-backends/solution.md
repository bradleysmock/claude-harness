# Solution

**Ticket**: 0088
**Title**: Ticket storage interface with the committed backend

## Approach

A directory of ticket files stays the working form and persistence becomes a backend. This ticket ships only `committed`, rewires every reader, and adds the seams 0089 and 0090 need as calls that are today's behavior or no-ops.

## Components

| Component | Responsibility |
|-----------|----------------|
| `lib/gitio.py` | Git and ledger primitives parameterized by ref and remote policy (including never-remote); the single push function |
| `lib/storage/base.py` | `Protocol`, typed errors, registry with a `complete` flag |
| `lib/storage/committed.py` | Today's behavior |
| `lib/storage/digest.py` | Canonical approval digest |
| `lib/settings.py` (from 0086) | `[tickets] storage` and `epoch` |
| `lib/ticket.py` | CLI verbs of FR-4 |
| Hooks, gates, skills, scripts, documents | Interface only; delivery of code stays outside the backend |

## Interface contract
| Operation | Semantics |
|-----------|-----------|
| read, list, read_at(rev) | Network-free; `None` is absent; `StorageReadError` otherwise |
| claim | Ledger event, branch, worktree, stub, on the backend's ledger ref |
| ticket_dir | Working copy materialized by claim or fetch |
| control get/set/delete | Status, markers, approval, dependencies, verdicts, backend bindings |
| publish(event), fetch | FR-8; either can report "remote changed" and stop |
| preflight, approve, verify_approval | Called by build and deliver flows; `committed` adds no halt |
| close_stage, close_finalize, reopen, import_member | FR-9; a backend without git writes stages nothing |
| dirty_state, classify_path | Used by commit guard and diff hook |
| capabilities | `may_publish_documents`, `untrusted_documents`; briefs and PR, review, changelog paths consult them |

Migration operations (enumerate, import with outcome, remove, merge ledger) are added by 0089.

## Tech Choices

| Choice | Rationale |
|--------|-----------|
| File directory as working form | Gates and validators already work on files |
| Contract suite with a no-git stub | Fixes the bar before a second backend exists |
| Ship epoch refusal now | Clones on this version honor later migrations |

## Test Plan

| Requirement | Test Type   | Scenario(s) |
|-------------|-------------|-------------|
| FR-1 | Unit | Absent, unknown, local key, malformed file, run from a worktree |
| FR-2 | Content | Allow-list test over all shipped sources, written first as a shrinking list |
| FR-3 | Integration | Each reader: error blocks, absent differs, remote unreachable |
| FR-4 | Integration | Each verb; bad key or value rejected |
| FR-5 | Unit | `..`, glob characters, symlink escape |
| FR-6 | Integration | Claim, status, reopen, `--pr`, delivery all hit the function |
| FR-7 | Integration | Claim, design, approve, watcher drift, commit guard, coverage sidecar absent, refine marker, smoke revert, post-delivery rebase downgrade, `--pr`, cancel, abandon, reopen with stale remote branch, batch, ledger seeding, dependency cycles |
| FR-8 | Integration | Rejected push, diverged, unpushed, no upstream, no remote, uncommitted code |
| FR-9 | Contract | Both phases, failed push between them, member import |
| FR-10 | Integration | Marker, stale epoch, offline with and without a seen epoch |
| FR-11 | Unit | CRLF equals LF; document change differs |
| NFR-1 | Integration | Flat and nested; unreadable ledger blocks |
| NFR-2 | Contract | Stub passes through the CLI without document edits |

## Tradeoffs

- **Chose a wider interface now over extending later because**: later extension would mean editing the flows again.
- **Accepting risk of**: some operations have no real second implementation until 0089 or 0090.

## Risks

- A missed reader: the allow-list test covers all shipped sources.
- Prose-only flow steps cannot be characterized: move them into CLI calls first.
- Content tests to rewrite include 0003, 0033, 0039, 0078, 0081, autopilot-batch docs, and the patch targets in 0056.

## Implementation Order

1. Precondition: 0086 delivered and this branch rebased onto it.
2. Inventory readers and writers; shrinking allow-list test; characterization tests.
3. `gitio`, interface, digest, contract suite, committed backend.
4. CLI verbs; then hooks and gates, readers, documents, keeping tests green at each step.
