# Requirements

**Ticket**: 0091
**Title**: Review until blockers and majors are resolved, then one verification round

## Functional Requirements

1. A Python helper must return each loop's next action (`commit-first`, `review`, `repair`, `ready`, or `escalate`) for the `design`, `code`, and `batch` loops.
2. On `review` the helper must issue a round token that pins the content, and recording must fail if the content no longer matches it.
3. The helper must return `ready` only when the latest round has no BLOCKER or MAJOR and covers the current content, or the lead accepted exactly that content.
4. Content covers: design documents for the design loop; committed changes outside ticket directories plus the design documents for code and batch. A dirty tree must yield `commit-first`.
5. For code and batch rounds the helper must return the review scope: changes since the last reviewed commit, or the full change when that commit is not an ancestor of HEAD.
6. Recording must require one report per assigned panel, each ending in a per-severity count line that equals the parsed findings; any mismatch must record nothing.
7. The helper must assign finding ids, and recording must fail unless every open id is marked still present or resolved and every cited id is known.
8. The helper must return `escalate` when a resolved finding is reported as returned.
9. The helper must return `escalate` instead of another round once `max_rounds` rounds have run since the last grant (default 6, `[review] max_rounds` in the main checkout's committed `.harness.toml`, minimum 2).
10. Design flows (`/problem`, `/replan`, `/refine`, and autopilot spec remediation) must route every design edit back through the design loop.
11. Build, repair escalation, and batch review must follow the helper's action; craft polish must run at most once per build and be followed by a review.
12. On `escalate`, interactive flows must offer continue (grant), accept, or stop; autopilot must take at most one automatic grant per code or batch loop, none for design, and never accept.
13. `ticket approve` must refuse unless the design loop is `ready`.
14. `deliver-commit` and batch delivery must refuse, before changing anything, unless the code or batch loop is `ready`; a missing record must refuse until the lead accepts it explicitly.
15. Records must persist with the ticket in every storage mode, in a file only the helper writes.

## Non-Functional Requirements

1. A rebase or merge of the base that replays the reviewed change without conflict must stay `ready`.
2. An unreadable or unknown record, setting, or git result must exit non-zero.
3. `MAX_REPAIR_ATTEMPTS` must bound gate repair only.

## Test Strategy

| Type | Rationale |
|------|-----------|
| Unit | Decision table, report parsing, finding ids, settings |
| Integration | Content pinning, replay after rebase, delivery and approve refusal, storage modes |
| Content | Every flow follows the helper; no document states a fixed review cap |

## Acceptance Criteria

- An edit between `review` and `record` makes `record` fail.
- One well-formed MINOR beside a malformed BLOCKER header records nothing.
- A report quoting record syntax changes no decision.
- Delivery of a ticket or batch whose last change is unreviewed exits non-zero with nothing staged.
- An upstream edit next to a branch hunk, rebased cleanly, stays `ready`; a moved block does not.
- A resolved finding that returns, or six non-clean rounds, yields `escalate`.

## Open Questions

None.
