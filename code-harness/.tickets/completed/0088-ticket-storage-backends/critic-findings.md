## Round 1 — 2026-11-28

Panels active: Core, Python, Shell, Testing

**BLOCKER** · Core / Requirements coverage · `commands/problem.md:131` <!-- harness-finding-key commands/problem.md:131:BLOCKER:Core / Requirements coverage -->
No document calls `control set`; status, fields, and the refine marker are hand-edited (FR-4).

**MAJOR** · Core / Dimension 8 · `lib/storage/committed.py:536` <!-- harness-finding-key lib/storage/committed.py:536:MAJOR:Core / Dimension 8 -->
`approve` discards the push result, so a rejected push exits 0.

**MAJOR** · Core / Requirements coverage · `lib/ticket.py:506` <!-- harness-finding-key lib/ticket.py:506:MAJOR:Core / Requirements coverage -->
`deliver_publish` pushes main before any writability check (FR-10).

**MAJOR** · Core / Dimension 6 · `context/flows/autopilot-batch.md:72` <!-- harness-finding-key context/flows/autopilot-batch.md:72:MAJOR:Core / Dimension 6 -->
Batch ticket calls depend on an unstated working directory.

**MAJOR** · Core / Dimension 8 · `lib/storage/committed.py:183` <!-- harness-finding-key lib/storage/committed.py:183:MAJOR:Core / Dimension 8 -->
`ticket_dir` ignores detached worktrees, so a refine marker can read as absent.

**MAJOR** · Core / Dimension 8 · `hooks/stop_full_gate.py:150` <!-- harness-finding-key hooks/stop_full_gate.py:150:MAJOR:Core / Dimension 8 -->
Stop hooks probe git and settings in non-harness directories and can block them.

**MAJOR** · Core / Dimension 4 · `commands/replan.md:119` <!-- harness-finding-key commands/replan.md:119:MAJOR:Core / Dimension 4 -->
`replan` now commits on the ticket branch while the document says `main`.

**MINOR** · Core / Dimension 8 · `lib/storage/committed.py:35` <!-- harness-finding-key lib/storage/committed.py:35:MINOR:Core / Dimension 8 -->
A title with U+2028, vertical tab, or form feed can inject status fields.

**MINOR** · Python / Dimension 10 · `lib/storage/committed.py:629` <!-- harness-finding-key lib/storage/committed.py:629:MINOR:Python / Dimension 10 -->
`reopen` validates archived names only after creating the branch and worktree.

**MINOR** · Testing / Dimension 22 · `tests/test_0088_interface_only.py:37` <!-- harness-finding-key tests/test_0088_interface_only.py:37:MINOR:Testing / Dimension 22 -->
Patterns miss `Path(".tickets")` and "scan `.tickets/`" (problem.md:304, build-dry-run-ticket.md:29, review/SKILL.md:25).

**MINOR** · Core / Dimension 4 · `commands/solution.md:68` <!-- harness-finding-key commands/solution.md:68:MINOR:Core / Dimension 4 -->
Step says "commit to main" but `publish` commits on the ticket branch (also requirements.md).

**MINOR** · Core / Requirements coverage · `commands/changelog.md:84` <!-- harness-finding-key commands/changelog.md:84:MINOR:Core / Requirements coverage -->
`changelog` writes ticket titles without calling `may-publish`.

**MINOR** · Core / Dimension 8 · `hooks/pre_ticket_diff.py:145` <!-- harness-finding-key hooks/pre_ticket_diff.py:145:MINOR:Core / Dimension 8 -->
Bad-settings fallback misses worktree ticket writes; module docstring is stale.


## Round 2 — 2026-11-28

Panels active: Core, Python, Shell, Testing

No BLOCKER or MAJOR findings; all seven round-1 BLOCKER/MAJOR findings are fixed.

**MINOR** · Core / Dimension 8 · `hooks/ticket_commit_guard.py:162`
From a cwd below a nested project dir, the guard can skip the unpushed-ledger check.

**MINOR** · Core / Dimension 6 · `context/flows/autopilot-batch.md:34`
If `main` tracks nothing under `.tickets/`, ticket verbs run in a batch checkout resolve to the main checkout.

**MINOR** · Core / Requirements coverage · `context/spec-remediation.md:116`
"Append the `/refine` SHA to `refine-touched.md`" names no command; `control set` overwrites.
