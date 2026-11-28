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
| `lib/autopilot_watch.py`, `hooks/stop_full_gate.py` | Locate tickets only via `find()`; they read no settings |
| Gate scanners | Target-anchored exclusion per FR-11 (bandit matches substrings of full paths) |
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
| FR-5 | Unit | Newline, glob, case variant, hidden symlink to `.tickets`, tracked dir |
| FR-6 | Integration | Detached rebase, foreign and prunable entries; miss exit code; list, cancel, deliver with missing worktree |
| FR-7 | Integration | Resume, origin-only branch in a fresh clone, batch base, nested repo, failed add; deliver then reopen with a remote starts at `main` |
| FR-8 | Integration | Bad setting leaves ledger unchanged |
| FR-9 | Integration | Both values for ticket and batch; CLI exit codes |
| FR-10 | Content | Scan `lib/`, `hooks/`, documents; read steps fall back on miss; `docs/` and README default mention allowed |
| FR-11 | Integration | Planted finding reported scanning `<worktree>`; old and new roots skipped from project dir; failed resolution still scans |
| FR-12 | Integration | Run twice; rejected candidate leaves file byte-identical; timeouts still load |
| NFR-1 | Content | Imports limited to stdlib and `tomli` fallback |
| NFR-2 | Unit | Malformed file message contains path |
| NFR-3 | Integration | Existing suite green; custom root end to end including batch cleanup and `list_tickets` |

## Tradeoffs

- **Chose branch lookup over moving worktrees because**: moving live worktrees risks concurrent sessions.
- **Accepting risk of**: a model skipping the resolve step; an unsubstituted placeholder fails loudly.
- **Accepting that**: auto-detection depends on live worktrees, so `/init` persists the choice.
- **Accepting a break**: a `.worktrees` symlinked outside the project is rejected, with an error naming the symlink.

## Risks

- Content tests assert literals being removed (`test_0003`, `test_0008`, `test_0039`, `test_0067`, `test_0078`, `test_0080`, `test_0081`, `test_autopilot_batch_docs`, `test_ticket_archiving`, `test_multidev_ticketing_docs`); rewrite with equal strictness. `test_0047` and `test_0082` fixtures need real git worktrees.

## Implementation Order

1. Tests, then `lib/settings.py`.
2. Tests, then `lib/worktrees.py`.
3. Rewire `ticket.py`, watcher, stop hook, scanners.
4. Update documents and existing content tests, then `/init` and README.
