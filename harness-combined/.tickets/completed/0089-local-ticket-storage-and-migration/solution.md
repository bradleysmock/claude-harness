# Solution

**Ticket**: 0089
**Title**: Local-only ticket storage and migration to and from committed

## Approach

Add a `local` backend on the 0088 interface with a push guard, then a migration framework used here for `committed` and `local` and extended by 0090.

## Components

| Component | Responsibility |
|-----------|----------------|
| `lib/storage/local.py` | `.tickets/local/` in the main project dir; no git writes; ledger `refs/harness/tickets-local` |
| `lib/storage/guard.py` | Range check, plugged into 0088's single push function |
| `lib/storage/exclude.py` | Write, verify, and remove `info/exclude` entries |
| `lib/storage/base.py` | Adds enumerate, import with outcome, remove, merge ledger events |
| `lib/storage/migrate.py` | Plan, lock, marker, copy, verify, switch, remove; journal |
| `lib/settings.py` | Tighten-only override; last-used mode in `.harness/storage.json` |
| `commands/storage.md`, `init.md` | Migration, setup, collision report |
| `lib/autopilot_watch.py`, `base.py` | Discovery and approval through the backend; `local` dispatch keyed on approval digest |

Capability `may_publish_documents = false` gives a PR body of number and title only and suppresses review and changelog text. Only `.tickets/local/` is excluded.

## Migration order
| Step | to `local` | to `committed` |
|------|-----------|----------------|
| 1 | Lock, `main` equals remote, marker, recheck refusals | Same |
| 2 | Copy `completed/`, ledger-branch archives, and events into local; verify | Commit archives and merged events to the ledger branch; push; verify |
| 3 | One `main` commit: remove `completed/`, set mode and epoch; push | One commit: add `completed/`, set mode and epoch; push; verify |
| 4 | Remove ledger-branch archives, write ledger epoch | Write ledger epoch, then remove local sources |
| 5 | Clear marker | Clear marker |
A rejected push at step 3 resets only the migration commit, keeps sources and excludes, and clears the marker; the journal covers a crash between commit and push.

## Tech Choices

| Choice | Rationale |
|--------|-----------|
| `info/exclude` | A per-clone override must not edit tracked files |
| Ref outside `refs/heads` | `push --all` cannot publish it |
| Quiesced migration | Removes branch-history leaks and claim races |

## Test Plan

| Requirement | Test Type   | Scenario(s) |
|-------------|-------------|-------------|
| FR-1 | Unit | Precedence, vanished setting, override removed with local tickets |
| FR-2 | Integration | Each channel; each reader in `local`; hook never asks to push |
| FR-3 | Integration | Ticket file forced into history: every push site refuses; git error blocks |
| FR-4 | Integration | Missing exclude blocks; nested prefix; worktrees; pull never touches local tickets |
| FR-5 | Integration | Absent, corrupt, edited, re-approved after refine |
| FR-6 | Integration | Concurrent claims; shared claims raise the next number |
| FR-7 | Integration | Dry run; each refusal |
| FR-8 | Integration | Second clone blocked; resume; `--recover` after each step |
| FR-9 | Integration | CRLF, non-UTF-8, cancelled, abandoned; rejected push; interrupt at each step |
| FR-10 | Integration | Refusal and move logged and listed; archive never tracked or pushed |
| FR-11 | Integration | Missing flag; second-clone import with a collision |
| FR-12 | Integration | Stale clone blocked, then adopts in both directions; change without new epoch fails; `--this-clone` isolation |
| FR-13 | Integration | Setup choices and warnings |
| FR-14 | Integration | Dispatch once; edited or missing approval not dispatched; `committed` content-drift check unchanged |
| NFR-1 | Integration | 0088 characterization suite green |
| NFR-2 | Unit | Incomplete backend rejected by setup and migration |

## Tradeoffs

- **Chose refusing in-flight tickets over migrating them because**: branch history would carry documents.
- **Accepting risk of**: pushed history stays on the remote; pushes made outside the harness are not guarded.

## Risks

- Depends on 0088 (interface, push function, epoch refusal, digest).
- Teammates with an override cannot see each other's numbers; setup warns.

## Implementation Order

1. Exclusion, local backend passing the contract suite, approval digests.
2. Push guard and remote-inspection tests.
3. Migration framework and both directions; exit when the 0088 characterization suite is green.
4. Watcher support; then make `local` selectable: setup and documentation.
