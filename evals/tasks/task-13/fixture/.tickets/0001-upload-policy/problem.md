# Problem Statement

**Ticket**: 0001
**Title**: Upload policy

## Problem

The team disagrees on whether transient upload failures should be retried.

## Impact

- Behavior differs across environments.

## Success Criteria

- The retry behavior is defined once and applied everywhere.

## Out of Scope

- The backoff algorithm details.
