# Requirements

**Ticket**: 0087
**Title**: Per-folder engineering standards for multi-language repos

All paths are relative to the project dir (the folder holding `.tickets/`), including in nested repos.

## Functional Requirements

1. The loader must read `[[standards]]` entries (`path`, non-empty `files`) from committed `.harness.toml` only, rejecting unknown keys, a `standard` table, duplicate, absolute, `..`, `.`, or non-directory paths.
2. The resolver must resolve each file separately to the root document plus matching entries (whole path components), shallow to deep, then group files with identical chains into one labelled block each, never merging sibling scopes.
3. The merge unit must be a `##` section with its subsections, keyed by case-folded heading; a deeper one replaces a shallower one; fenced lines are not headings; only the root's title and preamble are kept.
4. A repeated `##` within one document or between documents of one entry must fail naming both; a document repeated in a chain counts once, at its deepest position.
5. The validator must check required sections, including stubs, against the merged result of every scope, so a scoped document only needs what differs.
6. Documents must be read from the main checkout, be regular `.md` files under 64 KiB inside the project after symlink resolution, and not under `.git`, `.harness`, or the worktree root.
7. A scoped document containing a root-only construct must fail: `gates`, `policy`, or `external_gates` blocks, `parallel_gate_limit`, `sarif_output`, `smoke_test_*`, `stale_threshold_days`, stack-advisor keys, `## Custom Sections`, `## Commit Lint`.
8. Every flow that loads standards (problem, build ticket and spec, write-spec) must first validate all scopes when a root document or any entry exists, and halt on non-zero exit.
9. The resolver must emit nothing and exit non-zero on any invalid input, and write output to a file under `.harness/` read in full; output over 128 KiB must fail.
10. Build must resolve per spec `target_file`; spec generation and `/problem` must load all labelled scopes; repair, escalation, and critic agents must receive the block for their files.
11. `/review` and `/critique` must resolve standards from the files under review when entries exist.
12. `/init` must offer entries for folders holding a language manifest, writing only after confirmation and idempotently.

## Non-Functional Requirements

1. With no entries, validator behavior, the existing include of `_standards.md`, and loaded context must be unchanged.
2. Discovery, merging, and validation are deterministic Python, independent of entry declaration order.
3. A ticket that adds or edits standards takes effect only after delivery.

## Test Strategy

| Type        | Rationale |
|-------------|-----------|
| Unit        | Matching, grouping, section merge, entry and key rejection |
| Integration | CLI against flat and nested fixture repos |
| Content     | Flows call the resolver and state the halt |

## Acceptance Criteria

- Resolving a `.py` and a `.ts` file together yields two blocks, and the `.ts` block has no Python-folder text.
- A scoped document containing only `## Language` validates when the root supplies `## Test strategy`.
- A mapping to a missing file exits non-zero, names it, and produces no output.
- A repo with no entries passes the existing standards tests unmodified.

## Open Questions

- Per-folder gate command overrides are deferred to a follow-up; confirm.
