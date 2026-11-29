# Critic findings

## Round 1 — 2026-11-28

**BLOCKER** · Core / Requirements coverage · `tests/test_0088_ticket_storage.py:580` <!-- harness-finding-key tests/test_0088_ticket_storage.py:580:BLOCKER:Core / Requirements coverage -->
`github` is registered complete without the contract suite, hook tests, or a delayed-visibility test (NFR-3).

**MAJOR** · Core / Leak · `lib/storage/push_guard.py:15` <!-- harness-finding-key lib/storage/push_guard.py:15:MAJOR:Core / Leak -->
The push guard does not match `.tickets/github/`; a force-added or un-excluded cache file would be pushed.

**MAJOR** · Core / Fail-open · `lib/storage/migrate.py:867` <!-- harness-finding-key lib/storage/migrate.py:867:MAJOR:Core / Fail-open -->
`--import-local` into `github` and a resumed run publish without a visibility check.

**MAJOR** · Core / Fail-open · `lib/storage/migrate.py:564` <!-- harness-finding-key lib/storage/migrate.py:564:MAJOR:Core / Fail-open -->
An origin whose visibility cannot be checked is only reported, not refused or confirmed.

**MAJOR** · Core / Data loss · `lib/storage/github.py:787` <!-- harness-finding-key lib/storage/github.py:787:MAJOR:Core / Data loss -->
A ticket the ledger calls closed but whose record stayed open is silently left behind by a migration out of `github`.

**MAJOR** · Core / Lost update · `lib/storage/github.py:607` <!-- harness-finding-key lib/storage/github.py:607:MAJOR:Core / Lost update -->
`adopt_confirm` compares nothing: a publish between preview and write is overwritten and its comments deleted.

**MAJOR** · Core / Stuck state · `lib/storage/github.py:440` <!-- harness-finding-key lib/storage/github.py:440:MAJOR:Core / Stuck state -->
After `adopt` discards a lost publish, its unrecorded comments stay as unlisted chunks that block everything.

**MAJOR** · Core / Flow deadlock · `lib/storage/github.py:670` <!-- harness-finding-key lib/storage/github.py:670:MAJOR:Core / Flow deadlock -->
A refine marker fails `preflight deliver` and no step clears it, so delivery can never be confirmed.

**MAJOR** · Core / Trust boundary · `commands/problem.md:326` <!-- harness-finding-key commands/problem.md:326:MAJOR:Core / Trust boundary -->
Critic and diagnosis dispatches pass ticket file paths, so issue text reaches a model without the untrusted wrapper.

**MINOR** · Core / Stuck state · `lib/storage/github.py:532` <!-- harness-finding-key lib/storage/github.py:532:MINOR:Core / Stuck state -->
The base digest is saved only at the end of publish; a later failure leaves publish, fetch, and adopt all refusing.

**MINOR** · Core / Overwritten edit · `lib/storage/github.py:359` <!-- harness-finding-key lib/storage/github.py:359:MINOR:Core / Overwritten edit -->
A web edit to the placeholder body is overwritten by the first publish.

**MINOR** · Core / Boundary validation · `lib/storage/github.py:564` <!-- harness-finding-key lib/storage/github.py:564:MINOR:Core / Boundary validation -->
`fetch` writes files named by record keys without checking them against the document list.

**MINOR** · Core / Identity · `lib/storage/github.py:300` <!-- harness-finding-key lib/storage/github.py:300:MINOR:Core / Identity -->
Two projects sharing one issue repository can bind to the same issue.

**MINOR** · Core / Adopt display · `lib/storage/trust.py:100` <!-- harness-finding-key lib/storage/trust.py:100:MINOR:Core / Adopt display -->
The preview does not say whether the last editor has write access.

**MINOR** · Core / Flow · `commands/reopen.md:14` <!-- harness-finding-key commands/reopen.md:14:MINOR:Core / Flow -->
Reopening a cancelled ticket reads a ledger archive `github` mode never writes.

**MINOR** · Core / Verb order · `context/flows/build-ticket.md:37` <!-- harness-finding-key context/flows/build-ticket.md:37:MINOR:Core / Verb order -->
Flows run `ticket-dir` before `sync`, which fails on a clone that has not fetched.

**MINOR** · Core / FR-7 · `lib/ticket_cli.py:255` <!-- harness-finding-key lib/ticket_cli.py:255:MINOR:Core / FR-7 -->
No flow tells the model to show the lead what `sync` changed.

**MINOR** · Core / Watcher refusal · `lib/autopilot_watch.py:713` <!-- harness-finding-key lib/autopilot_watch.py:713:MINOR:Core / Watcher refusal -->
`autopilot-watch start` reports "started" in `github` mode.

**OBS** · Core / Migration · `lib/storage/migrate.py:1092` <!-- harness-finding-key lib/storage/migrate.py:1092:OBS:Core / Migration -->
A web edit made during a migration into `github` can only be undone by hand on GitHub.

## Round 2 — 2026-11-28

Round 1 findings 1-8 fixed; finding 9 fixed except the path below.

**MAJOR** · Core / Trust boundary · `context/flows/build-dry-run-ticket.md:61`
The dry run's design critic reads ticket files without the untrusted wrapper. (Fixed, with `commands/replan.md`.)

**MINOR** · Core / Test quality · `tests/test_0090_migration.py:300`
The resumed-run and import visibility tests also pass on the uncheckable-origin refusal, so they do not isolate the repository check.

**MINOR** · Core / Test coverage · `tests/test_0090_github_backend.py:391`
No `github` test shows a refine marker refusing in code (`deliver_squash_batch`).

**OBS** · Core / Test change · `tests/test_0088_ticket_storage.py:609`
The publish added before `approve` applies to all four contract backends.

## Round 3 — 2026-11-29

Scope: the shared-key and two data-handling fixes (50743be, 1b02132). No BLOCKER or
MAJOR. The three MINORs named after round 2 (shared issue repository, stuck publish,
lost edit) are fixed by those commits. The findings below are open.

**MINOR** · Core / TOCTOU · `lib/storage/github.py:650`
`_rewrite_body` compares against the cached record and does not re-read the body before the PATCH, so an edit or a resumed publish in that window is overwritten.

**MINOR** · Core / TOCTOU · `lib/storage/github.py:470`
Typed text is checked once; text typed during a first publish is overwritten.

**MINOR** · Core / Resume · `lib/storage/trust.py:63`
A resumed first publish with changed text reads its own earlier body as a web edit; `adopt` is the only way out.

**MINOR** · Core / Lifecycle · `lib/storage/github.py:933`
`reopen` of a ticket with typed body text and no problem.md fails partway; recovery is `adopt`, delete the branch, reopen. Migration out of `github` also stops until adopted.

**MINOR** · Core / Provenance · `lib/storage/github.py:657`
If `accept` fails after the body rewrite, the next preview names the lead as last editor.

**MINOR** · Core / Discard · `lib/storage/trust.py:195`
Adopting over another clone's unfinished multi-chunk problem.md keeps only the body chunk without saying so.

**MINOR** · Core / Remedy text · `lib/storage/trust.py:193`
The over-long body error does not say to clear the issue body.

**MINOR** · Core / Resume · `lib/storage/github.py:247`
If another clone publishes before this one folds `sent`, an unchanged file reads as dirty (fails safe).

**OBS** · "Arrived" is inferred from digest equality; a body and unlisted problem.md comments print two preview sections; `commands/storage.md` should say to move a draft outside the ticket directory; records written before 50743be have no `key` (only the deleted scratch repository held any).
