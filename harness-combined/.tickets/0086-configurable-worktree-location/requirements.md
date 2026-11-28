# Requirements

**Ticket**: 0086
**Title**: Configurable worktree location with collision-free default

## Functional Requirements

1. A settings loader must read `[worktrees] dir` from `.harness/local.toml`, then `.harness.toml`, with the local file taking precedence.
2. With no setting, the resolver must return the common parent of existing `ticket/*` and `batch/*` worktrees when exactly one such parent exists inside the project.
3. With no setting and no single existing parent, the resolver must return `.worktrees`, or `.harness-worktrees` when `.worktrees` is a file, holds tracked files, or holds entries that are not worktrees of this repo.
4. The resolver must never auto-select a path under `.claude/` unless rule 2 finds existing harness worktrees there.
5. A configured dir must be rejected with a non-zero exit when it is absolute, escapes the project, has no hidden (dot-prefixed) first component, or is inside `.git`, `.tickets`, or `.harness`.
6. Lookup of an existing ticket or batch worktree must use `git worktree list` by branch, so a changed setting does not orphan in-flight tickets.
7. Before creating a worktree, the harness must ensure the root is git-ignored, appending to `.git/info/exclude` when no ignore rule matches.
8. `ticket.py worktree-path` must print the absolute worktree path for a ticket id, including the monorepo project offset used by callers.
9. All Python call sites and all command, flow, and skill documents must obtain the path from the resolver and must not hardcode `.worktrees/`.
10. `/init` must show the resolved root and let the lead persist a different one in `.harness.toml`.

## Non-Functional Requirements

1. Stdlib only; TOML via `tomllib` with the existing `tomli` fallback.
2. A malformed settings file must fail closed with the file path in the message, never fall back silently.
3. Repos with only `.worktrees/` and no settings file must behave exactly as before.

## Test Strategy

| Type        | Rationale |
|-------------|-----------|
| Unit        | Precedence, auto-detection, path validation |
| Integration | Real git repos, flat and monorepo, claim through cleanup |
| Content     | No hardcoded `.worktrees/` left in shipped documents |

## Acceptance Criteria

- A repo with `dir = ".claude/worktrees"` claims, gates, delivers, and cancels a ticket under that directory.
- A repo with no settings and existing `.worktrees/` ticket worktrees resolves to `.worktrees`.
- A ticket claimed before a setting change is still found and cleaned up after it.
- `dir = "../outside"` exits non-zero and creates nothing.

## Open Questions

- The `.claude/` variant could not be reproduced; auto-detection covers it only if its branches are `ticket/*` or `batch/*`.
