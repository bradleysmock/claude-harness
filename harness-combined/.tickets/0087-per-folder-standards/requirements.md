# Requirements

**Ticket**: 0087
**Title**: Per-folder engineering standards for multi-language repos

All paths are relative to the project dir (the folder holding `.tickets/`), including in nested repos.

## Functional Requirements

1. The loader must read `[[standards]]` entries (`path`, non-empty `files`) from the main checkout's working-tree `.harness.toml` only, rejecting unknown keys, a `standard` table, and duplicate, absolute, `..`, `.`, non-directory, or case-mismatched paths.
2. The resolver must normalize each input (project-relative by default, git-relative only when declared, absolute or worktree-prefixed), fail on outside paths (review and critique skip and report them), resolve root plus matching entries shallow to deep, and group identical chains into labelled blocks.
3. The merge unit must be a `##` section with its subsections, keyed by case-folded heading; deeper replaces shallower; fenced lines are not headings; every root line is retained (later `#` lines are body); only one `#` title and blank lines can precede a scoped document's first `##`, else fail.
4. A repeated `##` within one document or between documents of one entry must fail naming both; a document repeated in a chain counts once, at its deepest position.
5. The validator must check required sections, including stubs, against the merged result of every scope; entries with no root `_standards.md` must fail naming it.
6. Documents must be read from the main checkout, be regular `.md` files under 64 KiB inside the project after symlink resolution, and not under `.git`, `.harness`, or the worktree root.
7. A scoped document containing a root-only construct must fail: `gates`, `policy`, or `external_gates` blocks, `parallel_gate_limit`, `sarif_output`, `smoke_test_*`, `stale_threshold_days`, stack-advisor keys, `## Custom Sections`, `## Commit Lint`.
8. Every standards-loading flow must keep today's check and, when entries exist, also validate all scopes, skip the `_standards.md` include so resolver output is the only standards context, and halt on non-zero exit.
9. The resolver must atomically write a unique file under the main checkout's `.harness/standards/`, print its path only on success, and fail over 128 KiB. All-scope output must cover every distinct chain, including root-only: a base block (root preamble and sections no scope overrides) plus per-scope blocks with its version of every overridden section and every section its chain adds.
10. Build must resolve per spec `target_file`; spec generation and `/problem` must load all labelled scopes; repair, escalation, critic, and craft agents must receive the block for their files.
11. `/review` and `/critique` must resolve standards from the files under review when entries exist.
12. `/init` must offer entries for manifest folders through Python subcommands (discover, check candidate, write); while root required sections are unmet it must tell the lead to fill them and re-run; it writes only after confirmation, idempotently.

## Non-Functional Requirements

1. With no entries, validator behavior, the existing include of `_standards.md`, and loaded context must be unchanged.
2. Discovery, merging, and validation are deterministic Python, independent of entry declaration order.
3. A ticket's edits to standards prose take effect only after delivery; root `[gates]` and `[policy]` keep today's worktree behavior.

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
