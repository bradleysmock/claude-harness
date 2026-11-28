# Solution

**Ticket**: 0087
**Title**: Per-folder engineering standards for multi-language repos

## Approach

The root standards document stays the base layer; `.harness.toml` maps folders to extra documents.
A resolver CLI produces one labelled block per distinct chain, and flows read its output file.
Machine-read configuration stays root-only and is rejected elsewhere.

## Components

| Component | Responsibility |
|-----------|----------------|
| `lib/settings.py` (from 0086) | Return frozen `StandardsEntry(path, files)` records; reject bad shapes |
| `lib/standards.py` (new) | `resolve(project, files)` returning typed blocks; one `StandardsError`; `ROOT_ONLY` constant; CLI `resolve --files -- ...` or `--all` |
| `validators/standards_validator.py` | `--all-scopes` mode; positional form unchanged; works with entries but no root document |
| `commands/problem.md`, `context/critic-brief.md`, Phase 5 brief | Validate, load all scopes, pass blocks to critic |
| `context/flows/build-*.md`, `write-spec-*.md`, `repair-escalation.md` | Validate, resolve per target in Step 4b, pass to subagents |
| `skills/review`, `skills/critique` | Resolve by reviewed files; strip worktree prefixes first |
| `commands/init.md` | Offer mappings; create title-only documents that validate |
| `harness-reference.md`, README | Layout, precedence, root-only list |

Example: `path = "web"`, `files = [".tickets/standards/typescript.md"]`.

## Tech Choices

| Choice | Rationale |
|--------|-----------|
| Central mapping, not nested-file discovery | Reviewable; one document can serve several folders |
| Main checkout is authoritative | A branch cannot author its own constraints |
| `##` subtree override | Deterministic; no prose merging |
| Output file, not stdout | Large command output can be truncated and drop rules |

## Test Plan

| Requirement | Test Type   | Scenario(s) |
|-------------|-------------|-------------|
| FR-1 | Unit | Each rejected entry shape; local file ignored |
| FR-2 | Integration | Mixed multi-file grouping; sibling-prefix folder |
| FR-3 | Unit | Subsections, title, preamble, fenced `#` lines |
| FR-4 | Unit | Duplicate errors; repeated document deduplicated |
| FR-5 | Integration | Partial scope passes; deeper stub over good section fails |
| FR-6 | Integration | Missing, symlink escape, oversize, forbidden dirs, run from worktree |
| FR-7 | Unit | Parametrized over `ROOT_ONLY`; prose mentions allowed |
| FR-8 | Content | Each flow has validate and halt wording; no root document case |
| FR-9 | Integration | Non-zero exit leaves no output file, including stale ones |
| FR-10 | Content | Per-target and agent briefs |
| FR-11 | Content | Review and critique resolve only with entries |
| FR-12 | Integration | Manifest discovery skips vendored and worktree dirs; re-run is a no-op |
| NFR-1 | Integration | No-entry output identical; `test_0006` unmodified |
| NFR-2 | Unit | Shuffled entry order, same output |
| NFR-3 | Integration | Worktree edits do not affect resolution |

## Tradeoffs

- **Chose context-only scoping over per-folder gates because**: per-folder runs change coverage sidecars and scheduling.
- **Accepting risk of**: gates and written standards disagreeing for a folder until a follow-up.
- **Accepting that**: in one session an earlier folder's block stays in context, so each block is labelled with its target.

## Risks

- Required-section matching stays substring-based while override is exact; document that a renamed heading adds a section.
- 0086 must expose a loader that tolerates other tables; settle that API before step 2.
- Writing `.harness.toml` reuses 0086's validated writer.

## Implementation Order

1. Tests, then entry parsing (after 0086 lands).
2. Tests, then `lib/standards.py`.
3. Validator `--all-scopes`.
4. Flows, skills, briefs with content tests.
5. `/init` and documentation.
