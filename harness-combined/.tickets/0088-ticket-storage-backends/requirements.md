# Requirements

**Ticket**: 0088
**Title**: Selectable ticket storage (local, committed, GitHub Issues) with migration

## Functional Requirements

1. `/init` must ask for the storage mode and persist `[tickets] storage`; an absent setting must mean `committed`.
2. All ticket operations (claim, read, publish, list, deliver, cancel, abandon, reopen) must go through one storage interface in Python.
3. `ticket.py ticket-dir` and `ticket.py publish` must replace hardcoded ticket paths and `git add .tickets/` steps in commands, flows, and skills.
4. In `local` mode, no ticket file or ledger ref must be committed or pushed; ticket dirs must live at the main root and be excluded through `.git/info/exclude`.
5. In `github` mode, each ticket must be one issue: status as a label, `problem.md` and metadata in the body, other design documents in marked comments, and no ticket files committed.
6. In `github` mode, content must be read only from the harness-labelled issue and from comments by owners, members, or collaborators.
7. In `github` mode, publish must stop with a conflict when the remote content differs from the last synced digest.
8. A missing or unauthenticated `gh`, or an API failure, must fail the operation without falling back to another mode.
9. Ticket numbers must stay ledger-allocated four-digit ids in every mode; the issue number must be recorded as `external_id`.
10. Delivery, cancel, and reopen must close, label, or reopen the matching issue only after the code operation succeeds.
11. `ticket.py migrate-storage --to MODE` must default to a dry run listing every ticket and action, and change nothing without `--apply`.
12. Migration must verify each copied ticket before removing its source, switch the setting last, and be safe to re-run after interruption.
13. Migration out of `local` mode must require an explicit confirmation flag because content will leave the machine.
14. The commit-guard hook, watcher, health, velocity, sprint, status, and stale readers must work from the storage interface; the watcher must refuse non-`committed` modes.

## Non-Functional Requirements

1. `gh` is invoked with argument lists; document bodies are passed on stdin.
2. Existing `committed` projects must see no behavior change and need no migration.
3. Setup and migration to `github` must warn when the repository is public.

## Test Strategy

| Type        | Rationale |
|-------------|-----------|
| Unit        | Serialization round-trip, author filtering, migration planning |
| Integration | Temp repos with a bare remote; a fake `gh` executable |
| Content     | Documents use the CLI for paths and publishing |

## Acceptance Criteria

- After a full `local` ticket lifecycle, the bare remote contains no ticket path and no `harness-tickets` ref.
- Documents round-trip byte-identical through the fake GitHub backend.
- A comment from a non-collaborator never appears in a fetched ticket.
- Migrating committed to github to committed preserves every ticket's number and documents.

## Open Questions

- You chose "the issue is the ticket, including number". This design keeps ledger numbers instead; confirm or reject.
- Is it acceptable that the autopilot watcher supports only `committed` mode in this ticket?
