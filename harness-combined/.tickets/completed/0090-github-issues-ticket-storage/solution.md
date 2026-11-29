# Solution

**Ticket**: 0090
**Title**: GitHub Issues ticket storage and its migrations

## Approach

A `github` backend on the 0088 interface: documents in the issue, control state on the shared ledger branch, files as a cache. Extend 0089 migration to it.

## Components

| Component | Responsibility |
|-----------|----------------|
| `lib/storage/gh.py` | Transport with explicit host and repository |
| `lib/storage/codec.py`, `trust.py` | Chunking, markers; digest and author rules; `adopt` |
| `lib/storage/github.py` | Composition; gitignored cache; close is resumable after a delivery push; read_at returns current state |
| `lib/gitio.py`, `digest.py` | Compare-and-set, delete, strict fetch; per-document digest |
| `lib/storage/migrate.py`, `init.md`, watcher | `github` pairs, offer, warning, refusal |

Capability `untrusted_documents = true`; 0088's briefs then quote fetched text.

## Mapping
| File | Destination |
|------|-------------|
| `problem.md` | Issue body |
| `requirements.md`, `solution.md`, `critic-findings.md`, `requirements-findings.md` | Marked comments |
| `status.md`, `gate-findings.md`, `gate-findings.json`, `spec-coverage.md`, `refine-touched.md` | Control records |
Approval digests cover problem, requirements, and solution.

## Sync rules
- Publish: pending manifest (compare-and-set, owner), issue writes, promote; resume accepts old or pending digests. Per-clone `.harness/` holds only dirty and base state.
- Once a manifest exists, chunks are found by its comment IDs; unlisted non-writer comments are ignored. Dotfiles in the cache are ignored.
- Create order: ledger claim, issue with marker (repository, ticket, document, chunk, epoch), then binding. A retry adopts the single match of the same epoch; migrating back creates new issues.
- A revoked author's content stays readable by digest; a writer's later edit to it goes through `adopt`.
- Migration follows the 0089 step order, verifies the newline-normalized form, refuses non-UTF-8 in the dry run, and backs off on rate limits.
- A residual check-then-write race on issue text is detected by the next manifest check.

## Amendments from step 1 (2026-11-28, real `gh` against a scratch repository)

- An issue body over 262,144 bytes is "updated" with 200 OK and not stored: every publish reads back what it wrote.
- REST lists lag a create by 6–11 s: marker search and reads use GraphQL, which did not lag. This replaces the "List endpoints" choice below.
- Blank bodies are rejected (422) and NUL is altered: every chunk carries a marker line; NUL is refused.
- A publish writes new comments and never edits a listed one; only the issue body changes in place.
- `rewritten-tests.md` joins the issue documents. Control records mark a closed ticket's folder rather than trusting `status.md`.
- Titles are capped at 256 characters.
- Markers also carry a random key held in the ticket's control record, and a create retry matches on it: projects sharing an issue repository reuse numbers, names, and epochs.

## Tech Choices

| Choice | Rationale |
|--------|-----------|
| List endpoints, not search | Search lags after a create |
| Ledger numbers | Issue numbers share a sequence with PRs |
| Digest trust before author trust | Survives departures and web edits are explicit |

## Test Plan

| Requirement | Test Type   | Scenario(s) |
|-------------|-------------|-------------|
| FR-1 | Integration | Full lifecycle, cancel, abandon, reopen; remote inspected; unknown file |
| FR-2 | Unit | `GH_HOST`/`GH_REPO` set, edited setting |
| FR-3 | Integration | Interrupt after each write; deleted, extra, duplicate chunk; two publishers |
| FR-4 | Unit | Unbound issue, read-only and revoked authors, edit between adopt display and confirm |
| FR-5 | Integration | Concurrent writes; delete; edited label ignored; failed fetch |
| FR-6 | Integration | Stale cache with edited remote halts |
| FR-7 | Integration | Partial retry; remote change stops; dirty fetch refused |
| FR-8 | Integration | Hostile document stays quoted |
| FR-9 | Integration | Stale second clone cannot write |
| FR-10 | Integration | Create applied then fails; spoofed marker; delayed visibility |
| FR-11 | Integration | Four directions; github to committed to github |
| FR-12 | Integration | Public, unknown visibility, watcher refusal |
| NFR-1 | Unit | Argument list, stdin, timeout, second page |
| NFR-2 | Integration | Existing suite; local override in a github project makes no `gh` calls |
| NFR-3 | Integration | Each reader and hook in `github`, offline; refine marker; incomplete backend rejected |

## Tradeoffs
- **Chose `adopt` over accepting web edits silently because**: issue text is writable by more people than the repo.
- **Accepting risk of**: issue history stays after migrating away; a repository later made public exposes tickets and gate findings (the setup warning says so).

## Risks
- Depends on 0089 (migration, approval records) and 0088 (interface, capabilities, digest).
- A fake `gh` can drift: step 1 captures real responses from a scratch repository the lead names.

## Implementation Order
1. With 0088 and 0089 delivered and rebased: verify size limit, permissions, pagination, newlines on real `gh`; capture fixtures.
2. Transport, codec, control-record primitives.
3. Trust, backend, reader and hook tests, contract suite.
4. Migrations, behind the same completeness gate.
5. Make `github` selectable: setup, warning, watcher refusal, documentation.
