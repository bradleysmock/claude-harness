# Solution

**Ticket**: 0086
**Title**: Configurable worktree location with collision-free default

## Approach

One module computes every worktree path, anchored on the main checkout's project dir.
Existing worktrees are found only through git; the setting only decides where new ones go.
Documents ask the CLI for paths and creation instead of spelling them.

## Components

| Component | Responsibility |
|-----------|----------------|
| `lib/settings.py` (new) | Typed load of `[worktrees]`; validated writer; gate timeout keys untouched and not overridable locally |
| `lib/worktrees.py` (new) | `main_project_dir()`, `worktree_root()`, `branch_map()` (one git call, reused), `find()`, `create()`, `project_dir()` |
| `lib/ticket.py` | Replace every literal (including batch and reopen paths); `worktree path`, `project-dir`, `create` subcommands |
| `lib/autopilot_watch.py`, `hooks/stop_full_gate.py` | Locate tickets only via `find()`; error handling per FR-11 |
| Gate scanners | Exclude the resolved root explicitly (bandit `--exclude`, `os.walk` pruning) |
| `commands/`, `context/`, `skills/`, `agents/` | One resolve step in `harness-reference.md`; placeholders elsewhere |
| `skills/critique/SKILL.md` | Detect "inside a worktree" by comparing against `--git-common-dir` |
| `commands/init.md` | Show, confirm, persist the root (also when it is the default) |

## Tech Choices

| Choice | Rationale |
|--------|-----------|
| TOML at project root | Committed and team-visible; `.harness/` holds only the local override |
| Branch-based lookup | Git records where each worktree is; no state file to drift |
| Hidden directory plus explicit excludes | Hidden names alone do not stop bandit or directory walks |
| `.git/info/exclude` | Ignores a custom root without editing tracked files mid-claim |

## Test Plan

| Requirement | Test Type   | Scenario(s) |
|-------------|-------------|-------------|
| FR-1 | Integration | Precedence; run inside a worktree, flat and nested |
| FR-2 | Integration | One parent reused; two parents or invalid parent fall through |
| FR-3 | Unit | Each collision; junk ignored; both colliding fails |
| FR-4 | Unit | `.claude/worktrees` only with harness branches there |
| FR-5 | Unit | Each rejected shape: newline, glob, case variant, symlink, tracked dir |
| FR-6 | Integration | Detached rebase, main-checkout branch, foreign and prunable entries, miss |
| FR-7 | Integration | Ignored once; failed add raises and writes no stub |
| FR-8 | Integration | Bad setting leaves ledger unchanged |
| FR-9 | Integration | Both values for ticket and batch; CLI exit codes |
| FR-10 | Content | Scan `lib/`, `hooks/`, and documents; `docs/` and the README default mention allowed |
| FR-11 | Integration | Hook exit 2; watcher dispatches nothing |
| FR-12 | Integration | Write into a file with timeout keys, timeouts still load |
| NFR-1 | Content | Imports limited to stdlib and `tomli` fallback |
| NFR-2 | Unit | Malformed file message contains path |
| NFR-3 | Integration | Existing suite green; custom root end to end including batch cleanup and `list_tickets` |

## Tradeoffs

- **Chose branch lookup over moving worktrees because**: moving live worktrees risks concurrent sessions.
- **Accepting risk of**: a model skipping the resolve step; an unsubstituted placeholder fails loudly.
- **Accepting that**: auto-detection depends on live worktrees, so `/init` persists the choice.

## Risks

- Content tests assert literals being removed (`test_0003`, `test_0039`, `test_0067`, `test_0078`, `test_0080`, `test_0081`, `test_autopilot_batch_docs`, `test_ticket_archiving`); rewrite each assertion with equal strictness, none deleted.

## Implementation Order

1. Tests, then `lib/settings.py`.
2. Tests, then `lib/worktrees.py`.
3. Rewire `ticket.py`, watcher, stop hook, scanners.
4. Update documents and existing content tests, then `/init` and README.
