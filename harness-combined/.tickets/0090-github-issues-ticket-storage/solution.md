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
| `lib/storage/github.py` | Composition; gitignored cache; closed issue is the archive |
| `lib/gitio.py` | Adds compare-and-set, delete, strict fetch for control records |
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
- Publish writes issue content first, then the manifest by compare-and-set; per-clone `.harness/` holds only dirty and base state.
- Create order: ledger claim, issue with marker (repository, ticket, document, chunk, epoch), then binding. A retry adopts the single match of the same epoch; migrating back creates new issues.
- A revoked author's published content stays readable through its digest.
- A residual check-then-write race on issue text is detected by the next manifest check.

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
| FR-3 | Integration | Fresh clone after partial publish and deleted chunk |
| FR-4 | Unit | Unbound issue, read-only author, revoked author, edited chunk, adopt |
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
- **Accepting risk of**: issue history stays on GitHub after migrating away.

## Risks

- Depends on 0089 (migration, approval records) and 0088 (interface, capabilities, digest).
- A fake `gh` can drift: step 1 captures real responses from a scratch repository the lead names.

## Implementation Order

1. Verify size limit, permission endpoint, pagination, newline handling on real `gh`; capture fixtures.
2. Transport, codec, trust.
3. Control records, backend, reader and hook tests, contract suite.
4. Migrations, behind the same completeness gate.
5. Make `github` selectable: setup, warning, watcher refusal, documentation.
