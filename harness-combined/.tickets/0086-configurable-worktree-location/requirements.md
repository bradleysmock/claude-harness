# Requirements

**Ticket**: 0086
**Title**: Configurable worktree location with collision-free default

## Functional Requirements

1. The loader must read `[worktrees] dir` from `.harness/local.toml`, then `.harness.toml` (local wins per key), both from the main checkout's project dir (main root plus monorepo offset), even when run inside a worktree.
2. With no setting, the resolver must return the common parent of existing `ticket/*` and `batch/*` worktrees when exactly one parent exists inside the project and passes FR-5.
3. Otherwise it must return `.worktrees`, or `.harness-worktrees` when `.worktrees` is a file, holds tracked files, or holds a checkout of another repo; OS junk and empty leftovers are not collisions; if both collide it must fail.
4. The resolver must never auto-select a path under `.claude/` unless rule 2 finds harness worktrees there.
5. The resolver must reject, checking both the written and symlink-resolved forms, a root that is absolute, escapes the project, lacks a hidden first component, has a component outside `[A-Za-z0-9._-]`, matches `.git`, `.tickets`, or `.harness` case-insensitively, is a file, or holds tracked files.
6. Lookup must return only a git-listed, non-main, existing, in-project checkout matched by branch (or slug directory name when detached); on a miss, read paths must fall back or skip, cleanup must prune and still delete the branch, and path-consuming commands must error.
7. `create(branch, base)` must return an existing worktree, else attach the existing branch, else create it from base; it must validate the root, add a pattern anchored at the git top level to the exclude file (resolved from `git rev-parse --git-path info/exclude`), and fail if `git worktree add` fails.
8. `claim` and `reopen` must validate the root before writing any ledger event.
9. The CLI must expose, for a ticket or batch branch, the checkout root and the project dir inside it as separate commands, plus a create command.
10. All Python call sites and command, flow, skill, and agent documents must use the resolver; documents must use the placeholders `<worktree>` and `<project>`, never a shell variable, and must stop on non-zero exit or empty output.
11. Gate scanners must skip the worktree root only when it lies strictly inside the scan target, never when the target is the root or is under it.
12. `/init` must persist the root through a Python writer that leaves an identical value alone, replaces an existing table, parses the candidate before touching the file, and writes atomically.

## Non-Functional Requirements

1. Stdlib only; TOML read via `tomllib` with the existing `tomli` fallback.
2. A malformed settings file must fail closed with its path.
3. Repos with only `.worktrees/` and no settings must behave as before.

## Test Strategy

| Type        | Rationale |
|-------------|-----------|
| Unit        | Precedence, detection, validation, TOML writer |
| Integration | Real git repos, flat and nested, run from main and from a worktree |
| Content     | No hardcoded root or shell variable in shipped files |

## Acceptance Criteria

- With `dir = ".claude/worktrees"`, claim, gate, deliver, and cancel all work under it.
- A ticket claimed before a setting change is still found and cleaned up after it.
- `dir = "../outside"` exits non-zero, creates nothing, and leaves the ledger unchanged.
- A repo with a stray `.DS_Store` in `.worktrees` still resolves to `.worktrees`.

## Open Questions

- The `.claude/` variant could not be reproduced; auto-detection covers it only if its branches are `ticket/*` or `batch/*`.
