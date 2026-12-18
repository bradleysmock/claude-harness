# Problem Statement

**Ticket**: 0001
**Title**: Nightly report

## Problem

The reporter emits an empty file when there is nothing to report, confusing operators.

## Impact

- An empty output file is indistinguishable from a crash.

## Success Criteria

- A run with data produces a populated report.
- A run with no data produces a short summary saying nothing was found, rather than an empty file.

## Out of Scope

- Report styling.
