# Problem Statement

**Ticket**: 0089
**Title**: Local-only ticket storage and migration to and from committed
**Date**: 2026-11-28

## Problem

Ticket documents are committed, pushed, and archived into `main`.
Leads who do not want planning documents leaving their machine have no option, and an existing project cannot switch.

## Impact

- Planning documents reach remotes that some leads do not want them on.
- Such leads avoid the harness.

## Success Criteria

- A setup step chooses `local` or `committed`.
- A migration step switches between the two without losing ticket content.
- The pipeline from `/problem` to `/deliver` works in `local` mode.

## Out of Scope

- GitHub Issues mode (0090).
- Rewriting git history to erase previously pushed ticket files.
