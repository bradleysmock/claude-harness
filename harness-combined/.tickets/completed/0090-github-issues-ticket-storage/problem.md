# Problem Statement

**Ticket**: 0090
**Title**: GitHub Issues ticket storage and its migrations
**Date**: 2026-11-28

## Problem

Ticket state requires a `.tickets/` folder.
Leads who track work in GitHub Issues cannot use an issue as the ticket.

## Impact

- Teams duplicate tickets between GitHub and the repo, or avoid the harness.

## Success Criteria

- Setup and migration offer `github` alongside `local` and `committed`.
- Each ticket is one issue holding its design documents; local copies are a cache.
- The pipeline from `/problem` to `/deliver` works in `github` mode.

## Out of Scope

- Trackers other than GitHub Issues; GitHub Projects boards.
- Importing issues that the harness did not create.
