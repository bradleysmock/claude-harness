# Problem Statement

**Ticket**: 0092
**Title**: test-harness: standalone assess command and documented discovery output format
**Date**: 2026-12-17

## Problem

test-harness's discovery phases (`seam-map`, `risk-rank`, `harvest` → `oracle-extract` → `elicit`) produce a useful assessment of an unfamiliar codebase, but there is no way to run discovery alone and get a single result: the lead either steps through five commands by hand or runs `run-module`, which continues into `infra`, `characterize` and test writing. The artifacts discovery writes (`.test-harness/seam-map.md`, `risk-backlog.md`, `oracle-candidates.yaml`, `oracle-ledger.yaml`) have no documented format, so nothing outside test-harness's own commands can rely on them.

## Impact

- Assessing a codebase without committing to a test retrofit costs five manual steps and leaves five artifacts with no summary.
- code-harness (ticket 0093) and any later consumer cannot read discovery output safely; any change to a command's prose silently changes the shape.
- A future split into a separate discovery plugin has no contract to split along.

## Success Criteria

- `/test-harness:assess <path>` runs seam-map, risk-rank and oracle mining (harvest, extract, and elicit only when its existing condition holds), honours the existing human gates, and stops before `infra`. It never writes tests and never freezes a net.
- It writes one assessment report under `.test-harness/` that summarises seams, the risk ranking and oracle coverage, and links the underlying artifacts.
- The formats of `seam-map.md`, `risk-backlog.md`, `oracle-ledger.yaml` and the assessment report are documented in one place, with a format version, and the commands producing them reference it.
- A deterministic check (script) validates an artifact against its documented format; `assess` runs it on what it wrote.
- `run-module` reuses `assess` for its discovery steps instead of duplicating them.

## Out of Scope

- Splitting discovery into its own plugin.
- Any code-harness change (ticket 0093 consumes this).
- Recalibrating `kill_target`, risk weights or other thresholds.
