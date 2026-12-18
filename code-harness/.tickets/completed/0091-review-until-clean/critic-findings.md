## Round 1 — 2026-11-29

Panels active: Core, Python, HTTP API, Cryptography, Testing, AI/LLM

**BLOCKER** · Core / Requirements coverage (FR-15, FR-17) · `context/flows/autopilot-batch.md:105`
The batch flow commits member `review-ready` statuses after the last member's head, so delivery always refuses it as stale; no test performs the flow's commits.

**BLOCKER** · AI/LLM / Dimension 15 · `context/flows/build-ticket.md:27`
The "Storage calls" block (sync, brief as untrusted data, publish) was deleted.

**MAJOR** · Core / Dimension 9 · `lib/review_loop.py:332`
A changed batch member list can never be recorded: `record` rebuilds the snapshot with the previous list.

**MAJOR** · AI/LLM / Dimension 15 (FR-7) · `context/critic-brief.md:113`
A fan-out critic cannot tell whether another critic owns an open finding.

**MAJOR** · Core / Requirements coverage (FR-11) · `context/flows/autopilot-batch.md:97`
Batch polish runs Step 7b.5, which records a code-loop polish and returns to the single-ticket step.

**MAJOR** · Testing / Dimension 22 · `tests/test_0091_report.py:1`
Planned scenarios untested: critic-produced fixtures (FR-6), fresh clone (FR-5), rebased sibling delivery (FR-14), grant/accept clearing the unchanged-repair count (FR-9).

**MINOR** · Core / Dimension 4 · `context/harness-reference.md:81`
Stale step references after review-ready moved (also harness-reference:452; build-ticket:11,25,34; autopilot-batch:82; repair-escalation:39).

**MINOR** · Core / Dimension 8 · `lib/review_loop.py:211`
Any `.tickets` path component at any depth is excluded from content.

**MINOR** · Python / Dimension 10 · `lib/review_loop.py:438`
A non-UTF-8 file in the since-scope diff raises and blocks every later `next`.

**MINOR** · Core / Requirements coverage (FR-7, FR-8) · `lib/review_loop.py:515`
`Recurs:` on a MINOR/OBS block is neither validated nor honoured.

**MINOR** · HTTP API / Dimension 31 · `lib/storage/github.py:507`
`save_record` overwrites without comparing against the base digest (lost update between clones).

**MINOR** · Core / Dimension 6 · `context/flows/build-ticket.md:255`
No "already built, go to Step 7" branch for resuming the review loop.

**OBS** · Core / Alignment · `gates/incremental_scope.py:159`
The reconcile deviation is sound; `format_incremental_brief` and `critic_reconciler` now have no production caller.

## Round 2 — 2026-11-29

Panels active: Core, Python, HTTP API, Cryptography, Testing, AI/LLM

All six round 1 BLOCKER/MAJOR findings are fixed.

**MAJOR** · Testing / Dimension 22 · `tests/test_0091_loop.py:491`
No test commits a member status after the last member head and then delivers, so restoring the old `_check_batch` condition would break nothing.

**MINOR** · Core / Dimension 8 (TOCTOU) · `lib/ticket.py:617`
The `refine-touched.md` probe reads at each member head while ticket directories are now delivered from the batch tip, so a marker committed after a head is missed and then removed. Introduced by the round 1 repair.

**MINOR** · Testing / Dimension 22 · `tests/test_0091_loop.py:558`
The docstring says critic reports are recorded verbatim, but the test rewrites three with `str.replace` and does not assert the anchors exist.

**OBS** · Core / Dimension 8 · `lib/ticket.py:561`
Any file in a member's own ticket directory committed after review is delivered under `completed/`, as single-ticket delivery already does.

## Round 3 — 2026-11-29

Panels active: Core, Testing

The round 2 MAJOR is fixed. No new findings.

## Round 4 — 2026-11-29

Panels active: Core, Python, HTTP API, Cryptography, Testing, AI/LLM

The eight open MINOR items are fixed.

**MAJOR** · Core / Dimension 8 (fail closed) · `context/flows/build-ticket.md:115`
The "Already built" test can be true for an unbuilt or partly built ticket, which then skips the build.

**MAJOR** · Core / Dimension 8 (fail closed) · `context/flows/build-ticket.md:115`
Resuming after a `/review` rejection reaches `ready` on unchanged content, restoring `review-ready` with nothing addressed.

**MINOR** · Core / Dimension 4 · `context/flows/build-ticket.md:115`
The resume paragraph is misplaced and contradicts the steps around it.

**MINOR** · Core / Dimension 8 (recovery) · `lib/review_loop.py:463`
A save restores the working copy only on `StorageError`; a plain `RuntimeError` can leave a github clone stuck.

## Round 5 — 2026-11-30

Panels active: Core, Testing, AI/LLM

The round 4 findings are fixed.

**MAJOR** · Core / Dimension 8 (fail closed) · `context/flows/build-ticket.md:314`
A rejection is held only when the first `next` says `ready`; a change made before the rejection lets a clean incremental round write `review-ready` with the `/review` BLOCKER unaddressed.

**MINOR** · Core / Dimension 6 · `context/flows/build-ticket.md:68`
An already built ticket without local specs is told to run `/problem`.

**OBS** · AI/LLM / Dimension 15 · `context/flows/build-ticket.md:160`
Step 1 says to skip Step 2 for a rejected ticket, and Step 6 says to leave the status at `implementing`.

## Round 6 — 2026-11-30

Panels active: Core, Testing, AI/LLM

The round 5 findings are fixed. No BLOCKER or MAJOR.

**MINOR** · Core / Dimension 4 · `context/flows/build-ticket.md:64`
The `accept` option is a dead end for `implementing` and `changes-requested` tickets, since it does not set `review-ready`.

**MINOR** · Core / Dimension 6 · `context/flows/build-ticket.md:64`
The copy option omits `.harness/checkpoints`, so every spec would re-run over built code and could overwrite later tests.

## Round 7 — 2026-11-30

Panels active: Core, Testing, AI/LLM

The round 6 findings are fixed. No findings.
