## Round 1 — 2026-11-28

Panels active: Core, Python, Testing, Cryptography

**BLOCKER** · Core / Data loss · `lib/storage/migrate.py:479` <!-- harness-finding-key lib/storage/migrate.py:479:BLOCKER:Core / Data loss -->
Local sources never verified at the pushed destination are deleted (FR-9).

**BLOCKER** · Core / Data loss · `lib/storage/migrate.py:176` <!-- harness-finding-key lib/storage/migrate.py:176:BLOCKER:Core / Data loss -->
A partial copy is treated as a duplicate number on resume.

**BLOCKER** · Core / Shared state · `lib/storage/migrate.py:242` <!-- harness-finding-key lib/storage/migrate.py:242:BLOCKER:Core / Shared state -->
Imported local events can close another developer's live ticket.

**BLOCKER** · Core / Leak channel · `skills/critique/SKILL.md:145` <!-- harness-finding-key skills/critique/SKILL.md:145:BLOCKER:Core / Leak channel -->
`critique --comment` posts without `may-publish` (FR-2).

**BLOCKER** · Core / Recovery · `lib/storage/migrate.py:458` <!-- harness-finding-key lib/storage/migrate.py:458:BLOCKER:Core / Recovery -->
A crashed import reports its tickets as already published.

**BLOCKER** · Testing / Test plan · `tests/test_0089_migration.py:156` <!-- harness-finding-key tests/test_0089_migration.py:156:BLOCKER:Testing / Test plan -->
Missing to-committed, copy-interrupt, recovery, and incomplete-backend tests.

**MAJOR** · Core / TOCTOU · `lib/storage/migrate.py:263` <!-- harness-finding-key lib/storage/migrate.py:263:MAJOR:Core / TOCTOU -->
Sources are read before the marker; unverified archives can be removed.

**MAJOR** · Core / Recovery · `lib/storage/migrate.py:633` <!-- harness-finding-key lib/storage/migrate.py:633:MAJOR:Core / Recovery -->
`.keep` in completed/ crashes forward recovery.

**MAJOR** · Core / Recovery · `lib/storage/migrate.py:651` <!-- harness-finding-key lib/storage/migrate.py:651:MAJOR:Core / Recovery -->
Roll-back leaves staged deletions and new settings behind.

**MAJOR** · Core / Unverified removal · `lib/storage/migrate.py:641` <!-- harness-finding-key lib/storage/migrate.py:641:MAJOR:Core / Unverified removal -->
Forward recovery keeps a stale local copy and deletes the original.

**MAJOR** · Core / Marker ownership · `lib/storage/migrate.py:66` <!-- harness-finding-key lib/storage/migrate.py:66:MAJOR:Core / Marker ownership -->
Two machines can count as one owner; the journal is never read.

**MAJOR** · Core / Stranded tickets · `lib/storage/mode.py:104` <!-- harness-finding-key lib/storage/mode.py:104:MAJOR:Core / Stranded tickets -->
Adoption of `committed` silently strands in-flight local tickets.

**MAJOR** · Core / Fail-open · `lib/storage/mode.py:93` <!-- harness-finding-key lib/storage/mode.py:93:MAJOR:Core / Fail-open -->
A hand edit to `local` is accepted when only claims exist.

**MINOR** · Core / Listing · `lib/storage/migrate.py:455` <!-- harness-finding-key lib/storage/migrate.py:455:MINOR:Core / Listing -->
The apply-time duplicate error does not name the tickets.

**MINOR** · Core / Event merge · `lib/storage/migrate.py:244` <!-- harness-finding-key lib/storage/migrate.py:244:MINOR:Core / Event merge -->
Shared event merge drops `reopened` history.

**MINOR** · Core / Verify before write · `lib/storage/migrate.py:207` <!-- harness-finding-key lib/storage/migrate.py:207:MINOR:Core / Verify before write -->
The collision archive is written without verifying the exclude.

**MINOR** · Core / Push guard · `lib/storage/__init__.py:76` <!-- harness-finding-key lib/storage/__init__.py:76:MINOR:Core / Push guard -->
A push from a checkout top level of a nested project runs no check.

**MINOR** · Core / Interrupted return · `lib/storage/migrate.py:571` <!-- harness-finding-key lib/storage/migrate.py:571:MINOR:Core / Interrupted return -->
A crash in `--this-clone` return can leave an unrunnable state.


## Round 2 — 2026-11-28

Panels active: Core, Python, Testing, Cryptography

**BLOCKER** · Core / Unverified removal · `lib/storage/migrate.py:435` <!-- harness-finding-key lib/storage/migrate.py:435:BLOCKER:Core / Unverified removal -->
A resume off `main` can remove ledger archives with no commit on origin.

**BLOCKER** · Core / Data loss · `lib/storage/migrate.py:560` <!-- harness-finding-key lib/storage/migrate.py:560:BLOCKER:Core / Data loss -->
Resume skips all refusals and discards edits made since the interrupt.

**BLOCKER** · Core / Unverified removal · `lib/storage/migrate.py:392` <!-- harness-finding-key lib/storage/migrate.py:392:BLOCKER:Core / Unverified removal -->
Restore deletes untracked directories it cannot prove it created.

**BLOCKER** · Core / Data loss · `lib/storage/migrate.py:260` <!-- harness-finding-key lib/storage/migrate.py:260:BLOCKER:Core / Data loss -->
A second collision overwrites an earlier archive entry.

**BLOCKER** · Core / Shared state · `lib/storage/migrate.py:195` <!-- harness-finding-key lib/storage/migrate.py:195:BLOCKER:Core / Shared state -->
A same-slug claim by another developer is not treated as a collision.

**MAJOR** · Core / Recovery · `lib/storage/migrate.py:760` <!-- harness-finding-key lib/storage/migrate.py:760:MAJOR:Core / Recovery -->
Forward recovery after archive removal omits cancelled and abandoned tickets.

**MINOR** · Core / Rollback · `lib/storage/migrate.py:456` <!-- harness-finding-key lib/storage/migrate.py:456:MINOR:Core / Rollback -->
Rejected-push cleanup can remove directories tracked before the run.

**MINOR** · Core / Recovery · `lib/storage/migrate.py:785` <!-- harness-finding-key lib/storage/migrate.py:785:MINOR:Core / Recovery -->
Rolling back an import can reset a commit that is already pushed.

**MINOR** · Core / Interrupted override · `lib/storage/migrate.py:686` <!-- harness-finding-key lib/storage/migrate.py:686:MINOR:Core / Interrupted override -->
A crash between settings and state leaves `--this-clone` unable to finish.

**MINOR** · Core / Consistency · `lib/storage/migrate.py:807` <!-- harness-finding-key lib/storage/migrate.py:807:MINOR:Core / Consistency -->
`setup` and mode resolution disagree about closed shared claims.


## Round 3 — 2026-11-28

Panels active: Core, Python, Testing

No BLOCKER or MAJOR findings; all six round-2 BLOCKER/MAJOR findings are fixed.

**MINOR** · Core / Recovery · `lib/storage/migrate.py:879`
A second recovery can read the newest, empty removal commit and omit cancelled and abandoned tickets (they stay in ledger history).

**MINOR** · Core / Recovery · `lib/storage/migrate.py:438`
A run commit left unpushed under a later commit is not pushed on resume; `--to committed` can then report completion while origin keeps the old settings.
