# Solution

**Ticket**: 0091
**Title**: Review until blockers and majors are resolved, then one verification round

## Approach

A ticket is ready only when the latest review is clean and covers the current content. `lib/review_loop.py` owns that rule and its records. Flows do what it says, and `approve` and delivery call it themselves.

## Components

| Component | Responsibility |
|-----------|----------------|
| `lib/review_loop.py` (new) | Frozen dataclasses for round, grant, accept, polish; `Action` enum; pure `decide()`; CLI `next`, `record`, `grant`, `accept` |
| `review-record.json` in the ticket dir | Helper-only, atomic writes; added to `github` `UPLOADED_CONTROLS` so it stays off the issue |
| `gates/critic_finding_parser.py` | Strict mode: header blocks only, count line, `Still:`, `Resolved:`, `Recurs:` |
| `context/critic-brief.md`, `agents/critic.md` | Count line (`Findings: BLOCKER=n MAJOR=n MINOR=n OBS=n`) and id labels |
| `lib/ticket.py`, `lib/ticket_cli.py` | Refusal in `deliver_commit`, `deliver_squash_batch`, and `approve` |
| `lib/settings.py` | `[review] max_rounds`; wrong type, below 2, or unknown key raises; no local override |
| `problem.md`, `replan.md`, `refine.md`, `spec-remediation.md` | Design loop |
| `build-ticket.md`, `repair-escalation.md`, `autopilot-ticket.md`, `autopilot-batch.md`, `deliver-ticket.md` | Code and batch loops |
| `init.md`, `harness-reference.md`, `README.md` | New rule, setting, narrowed `MAX_REPAIR_ATTEMPTS` |

## Pinning and coverage

- `next` returns the token, content id, scope, open ids, and resolved ids; `record` takes the token and one report per panel.
- Design content id: `approval_digest` from `lib/storage/digest.py`.
- Code content: reviewed commit and base. Current when `git merge-tree --write-tree --merge-base=<base> <new base> <reviewed>` matches HEAD outside ticket dirs (nested projects included) and the design digest is unchanged. Needs git 2.40; older exits non-zero.
- Dirty means tracked or untracked non-ignored changes outside ticket dirs.
- Batch: the record lives in the lead member's ticket dir on the batch branch and covers that branch.

## Decision order

1. Dirty: `commit-first`. Accepted content: `ready`. No round: `review`.
2. Latest clean: `ready` if current; else `escalate` at the cap, else `review`.
3. Latest blocking with a newer grant: `review` if content changed, else `repair`.
4. Latest blocking: `escalate` on recurrence or cap; else `review` if changed, else `repair`.

## Flow behaviour

| Action | Interactive | Autopilot |
|--------|-------------|-----------|
| `repair` | Fix all BLOCKER/MAJOR, then ask again | Same |
| `ready` | Present; do not auto-fix MINOR/OBS | Continue |
| `escalate`, code or batch | Ask: grant, accept, or stop (`changes-requested`) | Grant once, run escalation diagnosis, then rewrite if still blocking; next `escalate` stops |
| `escalate`, design | Ask; stop leaves the ticket unapproved at `solution` | Bail |

## Test Plan

| Requirement | Test Type | Scenario(s) |
|-------------|-----------|-------------|
| FR-1 | Unit | Every decision branch per loop |
| FR-2 | Integration | Edit between `next` and `record`; reused token |
| FR-3 | Unit | Clean current, clean stale, accepted, later edit |
| FR-4 | Integration | Dirty, untracked, nested project, design edit after code review |
| FR-5 | Integration | Several commits since review; rewritten history |
| FR-6 | Unit | Malformed headers, count mismatch, missing panel, finding table |
| FR-7 | Unit | Missing label, unknown id, moved lines |
| FR-8 | Unit | Returned versus still present |
| FR-9 | Unit | Default, invalid values, grant reset |
| FR-10 | Content | Each design flow returns to `next` after edits |
| FR-11 | Content | Polish once; actions mapped |
| FR-12 | Unit | Second automatic grant and design grant refused |
| FR-13 | Integration | Approve refused, then allowed |
| FR-14 | Integration | Single and batch refusal, missing record, rebased sibling |
| FR-15 | Integration | Round trip in committed, local, and github modes |

## Tradeoffs

- **Chose a helper-only record over markers in `critic-findings.md`**: report text cannot be read as state; existing consumers are unchanged.
- **Chose replaying the reviewed change over hashing a diff**: independent of diff settings and context lines.
- **Accepting**: more rounds and cost; tickets in flight need one explicit acceptance at delivery or approval.

## Risks

- A shell-capable agent can forge the record or accept as lead. This catches omission, not deceit (#14).
- Finding labels are the critic's judgment; a mislabel delays or causes escalation. The cap still bounds it.
- A finding never fixed is not a recurrence; only the cap stops it.
- Assertions of the old limits (`test_0033`, `test_0044`, `test_0066`, `test_0081`) are replaced with assertions of the new rule, not deleted.

## Implementation Order

1. `decide()`, dataclasses, record file.
2. Strict parsing, ids, critic brief.
3. Pinning, replay, settings, CLI.
4. Refusal in approve and delivery.
5. Design flows, then code and batch flows.
6. Reference, README, old tests.
