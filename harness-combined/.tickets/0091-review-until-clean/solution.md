# Solution

**Ticket**: 0091
**Title**: Review until blockers and majors are resolved, then one verification round

## Approach
A ticket is ready only when the latest review is not blocking and covers the current content. `lib/review_loop.py` owns that rule and its records. Flows do what it says, and `approve` and delivery call it themselves.

## Components
| Component | Responsibility |
|-----------|----------------|
| `lib/review_loop.py` (new) | Dataclasses, `Action` enum, pure `decide()`; CLI `next --panels`, `record <token>`, `grant --by lead\|auto`, `accept <content-id>`, `polish` |
| `review-record.json`, `review-batch.json` | Helper-only, atomic; committed or published by the helper; in `github` `UPLOADED_CONTROLS`; a reopen starts fresh |
| `gates/critic_finding_parser.py`, `critic-brief.md`, `agents/critic.md` | Strict grammar: header blocks only; `Still: F3` / `Resolved: F3` lines; `Recurs: F2` inside a block; last line `Findings: BLOCKER=n MAJOR=n MINOR=n OBS=n` |
| `gates/incremental_scope.py`, `critic_reconciler.py` | Brief built from the record's finding text; reconcile stays display-only |
| `lib/ticket.py`, `lib/ticket_cli.py`, `lib/settings.py` | Refusals; `[review] max_rounds`, invalid values raise |
| `problem.md`, `replan.md`, `refine.md`, `spec-remediation.md` | Design loop |
| `build-ticket.md`, `repair-escalation.md`, `autopilot-ticket.md`, `autopilot-batch.md`, `deliver-ticket.md` | Code and batch loops; flows pass the panel set to the critic |
| `doctor`, `init.md`, `harness-reference.md`, `README.md` | git 2.40 check, new rule, narrowed `MAX_REPAIR_ATTEMPTS` |

## Evaluation inputs
- Tip is the branch being reviewed or delivered, never ambient `HEAD`; base is its merge base with `main`; dirty means non-ignored changes outside ticket dirs in that branch's worktree.
- Design ids use `approval_digest`. Unchanged tip content and base is current without replay.
- Otherwise `git merge-tree --write-tree --merge-base=<reviewed base> <new base> <reviewed>` must equal the tip outside ticket dirs. Exit 1 or a missing object means stale; other failures exit non-zero.
- Batch delivery keeps record files out of member ranges and writes them to the lead member's archive.

## Decision order
Dirty: `commit-first`. Accepted: `ready`. A second rejected record: `escalate`. No round: `review`. Latest not blocking: `ready` if current, else `review`. Latest blocking: `escalate` on recurrence, cap, or a second unchanged `repair`, unless a newer grant exists; else `review` if changed, else `repair`.

## Flow behaviour
| Action | Interactive | Autopilot |
|--------|-------------|-----------|
| `commit-first` | Commit only files the flow changed; otherwise ask | Same; otherwise stop |
| `review` | Spawn critics for the token's panels and scope | Same |
| `repair` | Fix all BLOCKER/MAJOR | Same for code and batch; design bails |
| `ready` | Present; do not auto-fix MINOR/OBS | Continue |
| `escalate` | Grant, accept, or stop (code: `changes-requested`; design: stays unapproved) | Code/batch: one grant, diagnosis, then rewrite if still blocking; then stop. Design: bail |

Full scope runs without `Mode: incremental`, so requirements coverage is checked; a since-commit scope runs with it.

## Test Plan
| Requirement | Test Type | Scenario(s) |
|-------------|-----------|-------------|
| FR-1 | Unit | Every decision branch per loop |
| FR-2 | Integration | Edit between `next` and `record`; reused token; changed panels |
| FR-3 | Unit | Still-present blocker with zero count; accept with stale id |
| FR-4 | Integration | Dirty, nested project, non-lead member design edit |
| FR-5 | Integration | Design-only edit, rewritten history, fresh clone |
| FR-6 | Unit | Malformed headers, count mismatch, missing panel, captured real reports |
| FR-7 | Unit | Missing mark, conflicting marks, unknown id, dropped panel |
| FR-8 | Unit | Returned versus still present |
| FR-9 | Unit | Each cap and retry; reset after clean; invalid setting |
| FR-10 | Content | Each design flow returns to `next` |
| FR-11 | Unit | Second `polish` refused |
| FR-12 | Unit | Second automatic grant, design grant; autopilot flow text |
| FR-13 | Integration | Approve refused, then allowed |
| FR-14 | Integration | Missing record, unreviewed tip, rebased sibling |
| FR-15 | Integration | Stale head, broken chain, wrong members, successful batch |
| FR-16 | Integration | Record, deliver, read archive in each storage mode |
| FR-17 | Content | Status write follows `ready` |

## Tradeoffs
- A helper-only record, not markers in `critic-findings.md`: report text cannot be read as state.
- Replaying the reviewed change, not hashing a diff: independent of diff settings and context lines.
- `review-ready` moves later, so the turn-end gate starts later; each review round still runs the gates.

## Risks
- A shell-capable agent can forge records or claim a lead grant or accept. This catches omission, not deceit (#14).
- Marks are the critic's judgment; the caps bound a mislabel.
- Tickets in flight need one explicit acceptance. More rounds cost more.
- Existing delivery and approve tests need a shared fixture that records a clean round through the helper; old-limit assertions (`test_0033`, `test_0044`, `test_0066`, `test_0081`) are replaced, not deleted.

## Implementation Order
1. `decide()`, dataclasses, record persistence.
2. Strict parsing, ids, critic brief.
3. Pinning, replay, settings, CLI.
4. Refusals and the shared test fixture.
5. Design flows, then code and batch flows.
6. Doctor, reference, README, old tests.
