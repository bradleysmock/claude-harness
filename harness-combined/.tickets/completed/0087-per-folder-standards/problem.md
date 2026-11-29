# Problem Statement

**Ticket**: 0087
**Title**: Per-folder engineering standards for multi-language repos
**Date**: 2026-11-28

## Problem

The harness reads exactly one `.tickets/_standards.md`, with a single `## Language` and `## Test strategy`.
A repo with, say, a Python service and a TypeScript client cannot state different rules for each folder.
Gates already detect several language stacks, but the standards given to the model do not follow them.

## Impact

- Leads of multi-language repos write mixed rules in one file, and the model applies them to the wrong code.

## Success Criteria

- Different standards documents apply to different folders, and one document can be reused by several folders.
- Work on a file receives the root standards plus only the standards for its folders.
- Repos with a single `_standards.md` behave as before.

## Out of Scope

- Per-folder gate command overrides, promotion policy, external gates, coverage thresholds, and commit lint.
- Running gate suites separately per folder.
