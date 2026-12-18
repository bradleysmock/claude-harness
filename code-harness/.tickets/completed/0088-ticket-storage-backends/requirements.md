# Requirements

**Ticket**: 0088
**Title**: Ticket storage interface with the committed backend

## Functional Requirements

1. The mode must come from `.harness.toml` in the main checkout (absent means `committed`); unknown or incomplete backends, any `[tickets]` key in `.harness/local.toml`, and a malformed settings file must block, hooks included.
2. Every reader and writer of ticket artifacts (per-ticket directories and archives; not standards, learnings, thresholds, milestones, templates, `.active`, or locks) must use one storage interface.
3. For readers that decide pass/fail or a mutation, a read error must raise, block, and differ from absent (display hook, attention, and report readers keep their tolerance); reads and lists must not use the network.
4. The CLI must provide `ticket-dir`, `publish`, `fetch`, control verbs (status, marker, approval, dependencies, verdict; typed values, key allow-list), `approve`, `verify-approval`, `preflight build|deliver`, `may-publish`, `sync`, and `brief <doc>` (content, wrapped as quoted data when untrusted); documents, gates, hooks, and skills must call them instead of editing control files.
5. Identifiers must be allow-listed and resolved paths contained in the ticket root.
6. Every harness push, including those now written as raw git in documents, must go through one function that consults the backend.
7. The `committed` backend must keep today's layout, commit messages, pushes, archives, sidecars, and approval check; `approve` writes today's fields and `verify-approval` adds no new halt in build or delivery.
8. `publish` must commit only ticket paths and report a rejected push with a distinct exit code (existing callers keep today's handling); `fetch` must only fast-forward, report what changed, and change nothing on dirty or diverged state.
9. Close must be two-phase (stage into the pending delivery commit, finalize after push) and the interface must support read-at-revision and importing a batch member's documents.
10. Every ticket write or ledger append (claim, publish, reopen, cancel, abandon, close, control writes) must refuse when the ledger holds a migration marker or a mode epoch different from `[tickets] epoch`; once a clone has seen an epoch, a failed ledger fetch must block them.
11. Approval digests must come from one byte-order-stable, newline-normalizing function over problem, requirements, and solution.
12. Each flow must call, as the solution lists, `sync` on entry, `publish` after writes, `preflight`, `verify-approval` per batch member, `brief` before any model reads a document, and `may-publish`; each does nothing in `committed` where nothing happens today.

## Non-Functional Requirements

1. Existing `committed` projects must see no behavior change, flat or nested, except: an existing but unreadable ledger blocks, and a malformed settings file blocks (hooks included). Offline fetch tolerance, skipped bad ledger lines, and report fallback scans stay.
2. Backends are added without editing command or flow documents, except setup and migration.

## Test Strategy

| Type        | Rationale |
|-------------|-----------|
| Integration | Characterization tests in temp repos with a bare remote, written before rewiring |
| Contract    | One backend suite, run against `committed` and a stub that makes no git writes |
| Content     | Documents and sources use the interface |

## Acceptance Criteria

- Behavioral and characterization tests pass unchanged; content and patch-target tests that pin old literals are listed and rewritten with equal strictness.
- Outside `lib/storage/` and an explicit allow-list, no shipped document, Python, or shell source holds a literal per-ticket path, branch-ref ticket read, ticket git command, or raw ticket push.
- A refine marker halts single and batch delivery.

## Open Questions

None.
