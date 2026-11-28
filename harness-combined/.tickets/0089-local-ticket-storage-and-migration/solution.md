# Solution

**Ticket**: 0089
**Title**: Local-only ticket storage and migration to and from committed

## Approach

Add a `local` backend on the 0088 interface with leak guards, then a backend-pair migration framework used here for `committed` and `local` and extended by 0090.

## Components

| Component | Responsibility |
|-----------|----------------|
| `lib/storage/local.py` | Ticket dir in the main project dir; no git writes; local `completed/`, `cancelled/`, `abandoned/`; ledger ref `harness-tickets-local` |
| `lib/storage/migrate.py` | Plan, claim lock, copy, verify, remove, switch; journal |
| Guards | Delivery history check; PR body, review comment, changelog, and hook suppression |
| `lib/ticket.py`, `commands/storage.md`, `init.md` | CLI, migration, setup question |
| `lib/autopilot_watch.py` | Refuse `local` mode |

Only numbered ticket dirs, the three archives, and `local-archive/` (excluded in every mode) are excluded; standards, learnings, templates, and thresholds stay tracked.

## Tech Choices

| Choice | Rationale |
|--------|-----------|
| Separate local ledger ref | A shared ref would push local titles on every claim |
| Quiesced migration | Removes branch-history leaks and concurrent-claim races |
| Digests for approval | No ticket commit exists to approve |

## Test Plan

| Requirement | Test Type   | Scenario(s) |
|-------------|-------------|-------------|
| FR-1 | Unit | Precedence, vanished setting, override removed with local tickets |
| FR-2 | Integration | Remote inspected after full lifecycle; hook never asks to push local ledger |
| FR-3 | Integration | Edited document after approval halts build and delivery |
| FR-4 | Integration | Repo with remote: both ledger directions; next number fresh |
| FR-5 | Integration | Dry run; refusal clears marker; second clone claim and reopen blocked |
| FR-6 | Integration | Both directions, full file set, abandoned; interrupted run resumed |
| FR-7 | Integration | Refusal; archive never tracked or pushed |
| FR-8 | Unit | Missing flag |
| FR-9 | Integration | Setup choices; watcher refusal |
| FR-10 | Integration | Stale clone blocked; `--this-clone` leaves a second clone unaffected; failed fetch blocks |
| NFR-1 | Integration | Existing suite green |
| NFR-2 | Unit | `local` rejected until backend registered complete |

## Tradeoffs

- **Chose refusing in-flight tickets over migrating them because**: branch history would carry documents.
- **Accepting risk of**: history already pushed stays on the remote; local files are lost with the clone (setup says so).

## Risks

- Depends on 0088 (interface) and 0086 (resolver, settings).
- Teammates with a local override cannot see each other's numbers; setup warns.

## Implementation Order

1. Local backend passing the contract suite, with approval digests.
2. Leak guards and remote-inspection tests.
3. Migration framework, then both directions and epoch.
4. Make `local` selectable: setup question, watcher refusal, documentation.
