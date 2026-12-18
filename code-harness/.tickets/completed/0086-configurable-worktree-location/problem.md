# Problem Statement

**Ticket**: 0086
**Title**: Configurable worktree location with collision-free default
**Date**: 2026-11-28

## Problem

The harness hardcodes `.worktrees/` in `lib/ticket.py`, `lib/autopilot_watch.py`, `hooks/stop_full_gate.py`, and many command and flow documents.
Some installs have worktrees under `.claude/` instead (origin unconfirmed), and Claude Code itself uses `.claude/worktrees/`.
A lead cannot choose the location, and nothing checks whether the default collides with what a repo already uses.

## Impact

- Leads with an existing worktree convention get a second one, or flows that cannot find in-flight tickets.
- Changing the location by hand breaks hooks, delivery cleanup, and the autopilot watcher silently.

## Success Criteria

- The worktree root is configurable, and every harness code path and document honors it.
- With no configuration, the harness picks a location that does not collide with what the repo already has.
- In-flight tickets keep working when the setting changes.

## Out of Scope

- Moving existing worktrees to a new location.
- Changing Claude Code's own native worktree behavior.
