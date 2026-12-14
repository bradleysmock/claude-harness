# Problem Statement

**Ticket**: 0001
**Title**: Session timeout

## Problem

Users of shared kiosks stay signed in after they walk away.

## Impact

- The next person at the kiosk can act as the previous user.

## Success Criteria

- Idle sessions end automatically after a fixed period.
- A user whose session ended is returned to the sign-in screen.

## Out of Scope

- Single sign-on.
