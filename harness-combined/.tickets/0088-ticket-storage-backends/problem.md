# Problem Statement

**Ticket**: 0088
**Title**: Selectable ticket storage (local, committed, GitHub Issues) with migration
**Date**: 2026-11-28

## Problem

Ticket state requires a committed `.tickets/` folder: files are committed on ticket branches, pushed, and archived into `main`.
Leads who track work in GitHub Issues, or who do not want planning documents leaving their machine, have no option.
There is no way to move an existing project from one method to another.

## Impact

- Teams duplicate tickets between GitHub and the repo, or avoid the harness.
- Planning documents reach remotes that some leads do not want them on.

## Success Criteria

- A setup step chooses `local`, `committed` (today's behavior), or `github`.
- A migration step switches an existing project between any two without losing ticket content.
- The pipeline from `/problem` to `/deliver` works in all three modes.

## Out of Scope

- Trackers other than GitHub Issues; GitHub Projects boards.
- Rewriting git history to erase previously pushed ticket files.
- Importing issues that the harness did not create.
