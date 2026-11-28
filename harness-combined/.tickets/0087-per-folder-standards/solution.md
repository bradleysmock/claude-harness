# Solution

**Ticket**: 0087
**Title**: Per-folder engineering standards for multi-language repos

## Approach

Keep the root standards document as the base layer and let `.harness.toml` map folders to extra documents.
A resolver CLI computes the effective text for a set of files; commands load its output instead of `@`-including one file.
Machine-read configuration stays root-only and is rejected elsewhere, so nothing is silently ignored.

## Components

| Component | Responsibility |
|-----------|----------------|
| `lib/settings.py` (from 0086) | Parse and validate `[[standards]]` entries |
| `lib/standards.py` (new) | `scopes(repo)`, `resolve(repo, files)`, section merge, CLI `resolve` with `--files` or `--all` |
| `validators/standards_validator.py` | New `--all-scopes` mode; existing positional form unchanged |
| `commands/problem.md`, `commands/init.md` | Validate all scopes; load labelled output; offer mappings |
| `context/flows/`, `skills/review`, `skills/critique` | Resolve by target or reviewed files |
| `context/harness-reference.md`, README | Document layout, precedence, root-only keys |

Example: `path = "web"`, `files = [".tickets/standards/typescript.md"]`.

## Tech Choices

| Choice | Rationale |
|--------|-----------|
| Central mapping, not discovery of nested files | Explicit, reviewable, lets one document serve several folders |
| Heading-level override | Predictable and deterministic; no prose merging |
| Longest and all ancestors apply | Matches how directory-scoped rules are usually read |

## Test Plan

| Requirement | Test Type   | Scenario(s) |
|-------------|-------------|-------------|
| FR-1 | Unit | Valid, missing key, wrong type |
| FR-2 | Unit | Root, parent, child ordering |
| FR-3 | Unit | Sibling-prefix folder not matched |
| FR-4 | Unit | Deeper wins; same-depth duplicate errors |
| FR-5 | Integration | Partial scoped document passes via root |
| FR-6 | Integration | Missing, escaping, stub documents |
| FR-7 | Unit | Each root-only key in a scoped document |
| FR-8 | Content | Flows resolve per `target_file` |
| FR-9 | Content | `problem.md` loads labelled scopes |
| FR-10 | Content | Review and critique skills resolve by files |
| FR-11 | Content | `init.md` proposes manifest folders |

## Tradeoffs

- **Chose context-only scoping over per-folder gates because**: per-folder gate runs change coverage sidecars and suite scheduling.
- **Accepting risk of**: gates and written standards disagreeing for a folder until a follow-up ticket.

## Risks

- A lead puts `[gates]` in a folder document expecting it to work; the validator rejects it with the reason.
- Loading every scope in `/problem` grows context; print total size and warn past a fixed limit.
- A repo without a root document but with entries: required sections must then come from each scope.

## Implementation Order

1. Tests, then settings parsing for `[[standards]]`.
2. Tests, then `lib/standards.py`.
3. Validator `--all-scopes` mode.
4. Update commands, flows, skills, with content tests.
5. `/init` offer and documentation.
