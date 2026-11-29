# Solution

**Ticket**: 0091
**Title**: Review until blockers and majors are resolved, then one verification round

## Approach

One rule replaces the fixed round counts: a ticket is ready only when the latest review is clean and covers the current content. A small Python helper applies it from records appended to `critic-findings.md`. Flows ask the helper what to do next and do only that.

## Components

| Component | Responsibility |
|-----------|----------------|
| `lib/review_loop.py` (new) | Pure `decide()`; record parsing; digests; CLI `next`, `record`, `grant`, `accept` |
| Round records | Hidden `harness-review-round` JSON marker in each round section: loop, round, digest, finding ids and keys |
| `lib/settings.py` | Typed `[review] max_rounds` |
| `context/critic-brief.md` | Pin `No findings.`; accept a list of resolved findings; emit `Recurs: <id>` |
| `commands/problem.md`, `replan.md`, `refine.md` | Design loop; score-spec fixes feed back into it |
| `build-ticket.md`, `repair-escalation.md`, `autopilot-ticket.md`, `autopilot-batch.md` | Code loop; verify after craft polish |
| `deliver-ticket.md` | Refuse unless `ready` when code records exist |
| `harness-reference.md`, `README.md` | Describe the rule and setting |

## Decision order

1. No round recorded: `review`.
2. Digest accepted by the lead: `ready`.
3. Latest round clean: `ready` if its digest is current; else `escalate` at the cap, else `review`.
4. Latest round blocking, grant newer than it: `repair`, or `review` if content changed.
5. Latest round blocking: `escalate` on recurrence or cap; else `review` if content changed, else `repair`.

## Tech Choices

| Choice | Rationale |
|--------|-----------|
| Records in `critic-findings.md` | Already persisted in all three storage modes; no storage change |
| Design digest: bytes of the three design documents | Records and status writes do not invalidate it |
| Code digest: hash of the `merge-base...HEAD` diff outside `.tickets/`, without hunk headers or text-file index lines | Stable across a clean rebase; keeps whitespace; dirty tree is never `ready` |
| Recurrence: critic tags `Recurs: <id>`, plus exact key reappearing | "Same problem" is judgment, since lines move; the stop is decided in Python |
| Blocking means BLOCKER or MAJOR | Severity definitions unchanged |

## Test Plan

| Requirement | Test Type | Scenario(s) |
|-------------|-----------|-------------|
| FR-1 | Unit | Every branch of the decision order |
| FR-2 | Unit | Clean and current, clean and stale, accepted |
| FR-3 | Integration | Each kind of edit changes the digest |
| FR-4 | Unit | Tagged and exact-key recurrence; persisted finding is not recurrence |
| FR-5 | Unit | Default, configured, below minimum, grant reset |
| FR-6 | Unit | Prose-only report, `No findings.`, parsed findings |
| FR-7 | Content | Flows record only after fan-out verification |
| FR-8 | Content | Design flows call the helper before presenting |
| FR-9 | Content | Code flows call it; no attempt cap on review |
| FR-10 | Content | Escalation options in interactive flows |
| FR-11 | Unit | Second automatic grant refused |
| FR-12 | Integration | No records, stale, ready, rebased sibling |
| FR-13 | Integration | Records read back in committed, local, and github modes |

## Tradeoffs

- **Chose one digest rule over a separate verification step**: verification is just the review of the last change.
- **Chose records in the findings file over a new control key**: less code, but a hand edit can forge them.
- **Accepting risk of**: more rounds, so more time and usage; the cap bounds it per grant.

## Risks

- An agent can forge records or grant itself as lead. This catches omission, not deceit (#14).
- A finding that is never fixed is not a recurrence; only the cap stops it.
- A missed `Recurs` tag delays escalation to the cap.
- Existing tests assert the old limits (`test_0033`, `test_0081`, and `MAX_REPAIR_ATTEMPTS` wording in `test_0044`, `test_0066`). Replace those assertions deliberately; do not just delete them.
- A rebase with conflicts changes the digest and requires a new round. Intended.

## Implementation Order

1. `decide()` and record parsing, tests first.
2. Digests, settings, and CLI.
3. Critic brief changes.
4. Design flows.
5. Code flows, then delivery refusal.
6. Reference, README, and old tests.
