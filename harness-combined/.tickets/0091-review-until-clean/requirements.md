# Requirements

**Ticket**: 0091
**Title**: Review until blockers and majors are resolved, then one verification round

## Functional Requirements

1. A Python helper must return each loop's next action (`commit-first`, `review`, `repair`, `ready`, or `escalate`) for the `design`, `code`, and `batch` loops.
2. On `review` the helper must issue a token pinning the content and the panel set, and recording must fail if either differs.
3. A round must be blocking when it has a new BLOCKER or MAJOR, or marks one still present; the helper must return `ready` only for current content whose latest round is not blocking, or content the lead accepted by id.
4. Content must cover: the design documents for design; committed changes outside ticket directories plus the design documents for code; for batch, the same plus every member's design documents and the member list. A dirty tree must yield `commit-first`.
5. For code and batch the helper must return the scope: changes since the last reviewed commit, or the full change when a design document changed or that commit is missing or not an ancestor.
6. Recording must require one report per spawned critic, together covering the panel set, each ending in a count line equal to its parsed findings; any mismatch must record nothing.
7. The helper must assign ids to BLOCKER and MAJOR findings, supply their text to each later review, and require every open id to be marked by the report covering its panel (Core's for a dropped panel); "still present" must win over "resolved", unknown ids must fail, and acceptance must retire open ids.
8. The helper must return `escalate` when a resolved finding is reported as returned.
9. The helper must return `escalate`, naming the cause, after `max_rounds` consecutive blocking rounds, instead of another review when that many rounds have run since a clean round, after a second rejected record, and after a second `repair` with unchanged content. A grant or acceptance must reset these counts and the recurrence condition; a recorded round must reset the rejected count. `[review] max_rounds` in the committed `.harness.toml` defaults to 6, minimum 2.
10. Design flows (`/problem`, `/replan`, `/refine`, and autopilot spec remediation) must send every design edit back through the design loop.
11. Build, repair escalation, and batch review must follow the helper's action; the `review` skill must not report a ticket ready unless the helper does; the helper must refuse a second craft polish.
12. On `escalate`, interactive flows must show the cause and offer grant, accept, or stop. Autopilot must take at most one automatic grant per code or batch loop, only for a recurrence or cap, must not accept, and must stop on a design `repair` or `escalate`.
13. `ticket approve` must refuse unless the design loop is `ready`.
14. `deliver-commit` and batch delivery must refuse, before changing anything, unless the branch being delivered is `ready`; a missing record must refuse until accepted.
15. Batch delivery must also refuse unless member heads form a chain on the batch branch, end at its tip, and match the reviewed member list.
16. The helper must persist its record through ticket storage after every write, and enforcement must refuse an unpersisted record.
17. A build must set `review-ready` only after the code or batch loop is `ready`.

## Non-Functional Requirements

1. A rebase or merge of the base that replays the reviewed change without conflict must stay `ready`.
2. An unknown record, setting, or failed git command must exit non-zero.
3. `MAX_REPAIR_ATTEMPTS` must bound gate repair only.

## Test Strategy

| Type | Rationale |
|------|-----------|
| Unit | Decision table, report parsing, ids, settings |
| Integration | Pinning, replay, refusals, persistence in each storage mode |
| Content | Flows follow the helper; no document states a fixed review cap |

## Acceptance Criteria

- An edit between `review` and `record` makes `record` fail.
- An open blocker marked still present, with a zero count line, does not yield `ready`.
- Delivery of unreviewed content, or a batch with a stale last head, exits non-zero with nothing staged.
- A multi-commit clean rebase stays `ready`; a moved block does not.
- A returned finding, six blocking rounds, or a repair that changes nothing twice yields `escalate`.

## Open Questions

None.
