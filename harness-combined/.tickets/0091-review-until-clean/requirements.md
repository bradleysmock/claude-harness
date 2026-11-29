# Requirements

**Ticket**: 0091
**Title**: Review until blockers and majors are resolved, then one verification round

## Functional Requirements

1. A Python helper must decide each loop's next action (`review`, `repair`, `ready`, or `escalate`) from recorded rounds and the current content digest; flows must not decide it.
2. The helper must return `ready` only when the latest round has no BLOCKER or MAJOR and its digest equals the current digest, or the lead has accepted that exact digest.
3. Any change to reviewed content, including a minors-only fix, craft polish, a score-spec fix, or a refine edit, must make the helper require another round.
4. The helper must return `escalate` when the latest round reports a finding that was resolved earlier and has returned.
5. The helper must return `escalate` instead of another round once `max_rounds` rounds have run since the last grant; the default is 6, set by `[review] max_rounds` in the main checkout's `.harness.toml`, minimum 2.
6. Recording a round must fail on a report that yields no parsed finding and lacks the exact line `No findings.`.
7. A halted or incomplete fan-out must not be recorded as a round; a complete fan-out must count as one.
8. `/problem`, `/replan`, and `/refine` must run the design loop and present a ticket as ready only on `ready`.
9. Post-build review, repair escalation, and batch review must run the code loop under the same rules, replacing `MAX_REPAIR_ATTEMPTS` as the limit on review rounds.
10. On `escalate`, an interactive flow must show the reason and open findings and ask the lead to continue, accept, or stop; continuing grants a new round budget.
11. On `escalate`, autopilot must take at most one automatic grant per loop, for repair escalation, and after that must stop without delivering.
12. Delivery must refuse a ticket whose code-loop records exist and do not yield `ready`; a ticket with no code records must be delivered with a notice.
13. Round records must persist with the ticket in every storage mode and survive a new session.

## Non-Functional Requirements

1. A rebase that leaves the branch's own changes intact must not change the code digest.
2. An unreadable record, setting, or digest must fail closed with a non-zero exit.
3. `MAX_REPAIR_ATTEMPTS` must keep bounding gate repair.

## Test Strategy

| Type | Rationale |
|------|-----------|
| Unit | Decision table, record parsing, recurrence, settings |
| Integration | Digests and CLI against real repositories, including rebase |
| Content | Every flow calls the helper and states no fixed round cap |

## Acceptance Criteria

- A clean round followed by any content edit yields `review`, never `ready`.
- A finding that is fixed and then returns yields `escalate`.
- Six non-clean rounds under default settings yield `escalate`, and a lead grant allows more.
- A report with unparseable findings is rejected and records nothing.
- No flow document states a two-round cap on review.

## Open Questions

None.
