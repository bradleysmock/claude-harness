# Problem Statement

**Ticket**: 0093
**Title**: Hand off untested code to test-harness and respect its frozen characterization net
**Date**: 2026-12-17

## Problem

code-harness and test-harness are installed side by side but know nothing about each other. A code-harness ticket can change untested code with no prompt to characterize it first. Once test-harness has frozen a characterization net, code-harness does not protect it: `net-guard.sh` only blocks Write/Edit/NotebookEdit, only in sessions where test-harness is enabled, and only at the absolute paths in `.test-harness/frozen-net.txt`. code-harness builds in `.worktrees/XXXX-<slug>/`, where every path differs, and repairs can also edit through Bash. A build can therefore rewrite a frozen net file to make its own gate pass.

## Impact

- Changes to legacy code land without a behavioural safety net, even when test-harness is available to build one.
- The net-immutability invariant test-harness exists to guarantee is defeated by the normal code-harness build path, silently.
- Discovery output from 0092 (risk ranking, oracle ledger) goes unused when designing a ticket that touches assessed code.

## Success Criteria

- When a ticket's design touches files with no covering tests, `/problem` (and `/build` before writing code) names them and suggests `/test-harness:assess` or `/test-harness:run-module <path>`. Advisory only; it never blocks.
- A deterministic code-harness check compares every frozen-net file against its recorded sha256, resolved relative to the project so the same net is checked in a worktree. A changed, deleted or renamed net file fails the gate, whatever tool made the change.
- With no `.test-harness/frozen-net.txt`, or test-harness not installed, behaviour is unchanged.
- When 0092's assessment report exists for touched code, `/problem` loads it as design context (risk rank, oracle coverage), read through its documented format.

## Out of Scope

- Changing test-harness's own hook or manifest format beyond what 0092 documents.
- Making the handoff mandatory, or running test-harness commands automatically.
- Merging the two plugins.
