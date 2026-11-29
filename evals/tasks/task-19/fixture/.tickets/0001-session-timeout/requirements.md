# Requirements

**Ticket**: 0001
**Title**: Session timeout

## Functional Requirements

1. The system must end a session after 15 minutes without user input.
2. The system must keep an idle session open for 30 minutes before ending it.
3. The system must show the sign-in screen when a session has ended.

## Acceptance Criteria

- A session with no input for the configured idle period is ended.
- After a session ends, the next request shows the sign-in screen.
