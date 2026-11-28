# Requirements

**Ticket**: 0087
**Title**: Per-folder engineering standards for multi-language repos

## Functional Requirements

1. The settings loader must read `[[standards]]` entries, each with a folder `path` and a `files` list of repo-relative Markdown documents.
2. The resolver must return, for a given file, the root document followed by every matching entry's documents ordered from shallowest to deepest folder.
3. Folder matching must compare whole path components, so `services/api` does not match `services/api-v2/x.py`.
4. When two documents share a heading at the same level, the resolver must keep the deeper document's section and drop the shallower one; same-depth duplicates must fail with both file names.
5. The validator must check required sections against the merged result of every configured scope, so a scoped document only needs what differs.
6. The validator must exit non-zero when a listed document is missing, escapes the project, or contains stub-only required sections.
7. The validator must exit non-zero when a scoped document contains `[gates]`, `[policy]`, `[external_gates]`, `## Commit Lint`, or other root-only keys.
8. `/build` and `/write-spec` must load, for each spec, only the standards resolved for its `target_file`.
9. `/problem` and the design critic must receive every scope, each labelled with the folder it applies to.
10. `/review` and `/critique` must resolve standards from the files under review.
11. `/init` must offer to declare per-folder entries, proposing folders that contain a language manifest.

## Non-Functional Requirements

1. With no `[[standards]]` entries, validator output and loaded context must be unchanged.
2. Resolution is deterministic Python; the model never merges documents itself.
3. Documents are read from the project root checkout, never from a path outside it.

## Test Strategy

| Type        | Rationale |
|-------------|-----------|
| Unit        | Matching, ordering, merge, root-only key rejection |
| Integration | Validator and resolver CLI against fixture repos |
| Content     | Command and flow documents call the resolver |

## Acceptance Criteria

- In a fixture with Python and TypeScript folders, resolving a `.ts` file yields no Python-folder text.
- A scoped document containing only `## Language` validates when the root supplies `## Test strategy`.
- A mapping to a missing file exits non-zero and names it.
- A repo with no entries passes the existing standards tests unmodified.

## Open Questions

- Should per-folder gate command overrides follow as a separate ticket? This design defers them.
