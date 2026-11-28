# Problem Statement

**Ticket**: 0088
**Title**: Ticket storage interface with the committed backend
**Date**: 2026-11-28

## Problem

Commands, flows, hooks, and gates read ticket files and run ticket git commands directly, assuming a committed `.tickets/` folder.
No other storage method can be added (0089 local, 0090 GitHub Issues) without changing every one of them.

## Impact

- Leads cannot choose where tickets live.
- A reader missed by a later mode would leak documents or pass a gate on absent state.

## Success Criteria

- All ticket artifact access goes through one storage interface.
- Today's behavior is the `committed` backend and is unchanged.
- A later backend plugs in without editing command or flow documents.

## Out of Scope

- `local` mode, migration, and the setup question (0089).
- GitHub Issues mode (0090).
