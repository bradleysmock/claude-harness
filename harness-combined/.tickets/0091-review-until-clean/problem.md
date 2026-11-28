# Problem Statement

**Ticket**: 0091
**Title**: Review until blockers and majors are resolved, then one verification round
**Date**: 2026-11-28

## Problem

Review loops stop at a fixed round count even when blockers or majors remain, and the fixes made after the last round are never reviewed.
Current limits: `/problem` Phase 5 (2 rounds), `/replan` (2, second only for a blocker), post-build auto-repair (`MAX_REPAIR_ATTEMPTS`, default 3).

## Impact

- The lead is asked to approve designs whose latest changes nobody has reviewed.
- On 0088-0090, round 2 still found 2 blockers and 9 majors, and their fixes reached approval or hold unreviewed.
- Extra rounds happen only when the lead asks for them.

## Success Criteria

- Review continues until all blockers and majors are resolved.
- One review round happens after the last fix, to confirm that fix introduced nothing.
- A verification round that finds a new blocker or major puts the ticket back into the loop.
- No checkpoint reports a ticket as ready while its latest change is unreviewed.

## Out of Scope

- Changing which expert panels are loaded or how severity is defined.

## Open Questions

- Which loops: design (`/problem`, `/replan`) only, or also post-build and batch autopilot review? Assumed: all of them.
- If findings never converge, should there be a safety stop that hands the decision to the lead (for example after N rounds, or when a finding recurs)? The first design here needed 4 rounds.
- Does a change that only fixes minors also need the verification round? "After the last fix" suggests yes.
