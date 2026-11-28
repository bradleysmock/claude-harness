# Solution

**Ticket**: 0086
**Title**: Configurable worktree location with collision-free default

## Approach

Add a small settings module and one resolver that is the only place a worktree path is computed.
Existing worktrees are always found through git by branch; the setting only decides where new ones go.
Documents ask the CLI for the path instead of spelling it.

## Components

| Component | Responsibility |
|-----------|----------------|
| `lib/settings.py` (new) | Load and validate `.harness.toml` and `.harness/local.toml`; shared with tickets 0087 and 0088 |
| `lib/worktrees.py` (new) | `worktree_root(repo)`, `worktree_path(repo, slug, branch)`, `find_worktree(repo, branch)`, `ensure_ignored(repo, root)` |
| `lib/ticket.py` | Replace seven literals; add `worktree-path` subcommand |
| `lib/autopilot_watch.py`, `hooks/stop_full_gate.py` | Use the resolver |
| `commands/`, `context/`, `skills/` | A single "Resolve the worktree" step in `harness-reference.md`; other documents use the placeholder `$WT` and point to it |
| `commands/init.md` | Show, confirm, and persist the root; ignore entry follows it |

## Tech Choices

| Choice | Rationale |
|--------|-----------|
| TOML at project root | Committed and team-visible; `.harness/` is ignored so it can only hold the local override |
| Branch-based lookup | Git already records where each worktree is; no state file to drift |
| Hidden directory required | Keeps whole-tree ruff, pytest, and mypy runs from descending into worktrees |
| `.git/info/exclude` | Ignores a custom root without editing a tracked file mid-claim |

## Test Plan

| Requirement | Test Type   | Scenario(s) |
|-------------|-------------|-------------|
| FR-1 | Unit | Local overrides committed; neither present |
| FR-2 | Integration | One existing parent reused; two parents fall through |
| FR-3 | Unit | Tracked, foreign, and file collisions select the fallback |
| FR-4 | Unit | `.claude/worktrees` chosen only with harness branches there |
| FR-5 | Unit | Each rejected shape, including symlink escape |
| FR-6 | Integration | Change setting mid-ticket, then deliver and cancel |
| FR-7 | Integration | Custom root ends up ignored, once |
| FR-8 | Integration | Flat and `harness-combined`-style nested repos |
| FR-9 | Content | Scan shipped files for the literal outside an allow-list |
| FR-10 | Content | `init.md` contains the confirm-and-persist step |

## Tradeoffs

- **Chose branch lookup over migration of existing worktrees because**: moving live worktrees risks concurrent sessions.
- **Accepting risk of**: a model skipping the resolve step in prose; the content test and one shared step limit it.

## Risks

- The stop hook runs in the lead's cwd, which may itself be a worktree; resolve from the main root via `git rev-parse --git-common-dir`.
- With the fallback root, `pyproject.toml` exclude lists may need the new name; the hidden-directory rule covers default tool behavior.
- Tests that fake `.worktrees/` paths must keep passing under the default.

## Implementation Order

1. Tests, then `lib/settings.py`.
2. Tests, then `lib/worktrees.py`.
3. Rewire `ticket.py`, the watcher, and the stop hook.
4. Update documents and `/init`, with the content test.
5. README section for the setting.
