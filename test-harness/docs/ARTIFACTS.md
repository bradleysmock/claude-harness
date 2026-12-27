# test-harness artifact formats, version 1

Every file test-harness writes under `.test-harness/` has a fixed, versioned format. This document is the contract; `scripts/validate_artifact.py <kind> <path>` checks it (exit 0 conforms, 1 with `<path>:<line>: <rule>` lines, 2 on a usage error, a path resolving outside the project root, an unreadable file, an unknown version or missing PyYAML). Commands validate each artifact right after writing it, so a malformed artifact stops the pipeline before a human gate is spent on it. Consumers outside test-harness (code-harness ticket 0093) read the JSON assessment, not the prose.

Prerequisites: Python 3.10 or later and PyYAML (`pip install pyyaml`).

## Paths and naming

- **Project root:** the directory that contains `.test-harness/`, which is `${CLAUDE_PROJECT_DIR:-$PWD}` when a command writes it. Every path inside an artifact is relative to the project root, except the frozen-net manifest's entries (absolute; see below).
- **Module:** a root-relative path, `/`-separated, with no `./`, no `..`, no trailing `/`; the root itself is `.`. Examples: `src/payments`, `src/payments/ledger.py`, `.`.
- **Unit:** `<module>::<symbol>`, for example `src/payments/ledger.py::apply_rebate`.
- **Lies under:** path X lies under module M when X equals M or starts with `M/`. Every path lies under `.`.
- **Covers:** a unit or claim covers module M when its module part lies under M.
- **In scope:** a backlog module M is in scope for a target t when M lies under t or t lies under M.
- **Slug:** `_root` for `.`, otherwise the module with each `/` replaced by `__` (`src/payments` → `src__payments`). Per-target files are named by slug; a file that would collide with another target's slug is refused.

## Markers

| Artifact type | Marker |
|---|---|
| Markdown | first line `<!-- test-harness-artifact: <kind>/1 -->` |
| YAML, JSON | top-level `format: <kind>/1` |
| frozen-net manifest | a `# format: frozen-net/1` comment line; a manifest without one is read as v1 |

A marker naming another kind is a violation; a known kind with another version is exit 2.

## seam-map/1

File: `.test-harness/seam-maps/<slug>.md`, one per target, written by `/test-harness:seam-map <path>`.

```markdown
<!-- test-harness-artifact: seam-map/1 -->
Target: src/payments

| unit | collaborator | dependency class | seam type | substitution | refactor cost | enabling point |
|---|---|---|---|---|---|---|
| src/payments/ledger.py::apply_rebate | - | PURE | - | - | none | no |
| src/payments/ledger.py::post | db.session | IO | MODULE-MOCKABLE | patch ledger.session | low | no |
| src/payments/ledger.py::post | datetime.now | HIDDEN | REQUIRES-REFACTOR | inject a clock | medium | yes |
```

- `Target: <module>` is the first non-blank line after the marker. `seam-map` refuses to overwrite a map that names a different target.
- Exactly one table with exactly that header, one row per (unit, collaborator). Free text (the seam techniques available) may follow the table.
- `unit` is a unit that lies under the target. `collaborator` and `substitution` are never empty; write `-` for none. A literal `|` in a cell is written `\|`.
- Enums: dependency class `PURE|IO|HIDDEN`; seam type `INJECTABLE|MODULE-MOCKABLE|REQUIRES-REFACTOR|-`; refactor cost `none|low|medium|high`; enabling point `yes|no`.
- Coupling: `PURE` ⇔ seam type `-`, with refactor cost `none`; `INJECTABLE` → `none`; `MODULE-MOCKABLE` → `low`; `REQUIRES-REFACTOR` → `medium|high`.
- A unit with no collaborators has exactly one row, collaborator `-`, `PURE`. No two rows share a (unit, collaborator) pair.
- Enabling points are the units with any row marked `yes`.

## risk-backlog/1

File: `.test-harness/risk-backlog.md`, one per project, written by `/test-harness:risk-rank`, which always ranks the whole project root so ranks compare across targets.

```markdown
<!-- test-harness-artifact: risk-backlog/1 -->
## Wave 1
| rank | module | score | churn | blast radius | complexity | defect signal | seam cost |
|---|---|---|---|---|---|---|---|
| 1 | src/payments/ledger.py | 9.4 | 31 | 12 | 18 | 4 | low |
## Wave 2
| rank | module | score | churn | blast radius | complexity | defect signal | seam cost |
|---|---|---|---|---|---|---|---|
## Wave 3
| rank | module | score | churn | blast radius | complexity | defect signal | seam cost |
|---|---|---|---|---|---|---|---|
| 2 | src/util | 1.2 | 3 | 1 | 4 | 0 | unknown |
```

- `## Wave 1`, `## Wave 2`, `## Wave 3` in that order, each holding exactly one table with that header, even when it has no rows.
- Ranks are unique integers 1..N across all waves. Score, churn, blast radius, complexity and defect signal are non-negative numbers.
- Modules are unique and pairwise non-nested (no module lies under another).
- **Seam cost** is `none|low|medium|high|unknown` and is derived, never estimated: the highest refactor cost over the rows covering the module in the most specific seam map whose target covers the module (the longest such target), or `unknown` when no map covers it or that map has no row covering it. `assess_report.py` recomputes it and stops on any mismatch, printing the expected value.
- **Waves:** Wave 1 is high risk with a low seam cost (`none|low`); Wave 2 is high risk with a high seam cost (`medium|high|unknown`: an unknown cost ranks as high); Wave 3 is the long tail, any seam cost. Never move a high-risk module out of Wave 2 because it is hard to test.
- Because the backlog covers the whole root but seam maps exist only for assessed targets, most modules outside assessed targets read `unknown` and sit in Wave 2 when high risk. Their wave says how much of the project has been mapped, not a risk verdict on them.

## oracle-ledger/1 and claims/1

The project-wide ledger is `.test-harness/oracle-ledger.yaml`. Its only writer is `scripts/assess_report.py merge`; nothing else edits it. Staged input uses kind `claims`: `oracle-extract <path>` writes `.test-harness/mined/<slug>.yaml`, and `elicit --target <path>` writes `.test-harness/elicited/<slug>.yaml`.

```yaml
format: oracle-ledger/1
claims:
  - id: oc-src__payments__ledger.py-0007
    unit: src/payments/ledger.py::apply_rebate
    kind: postcondition
    statement: rebate never exceeds order subtotal
    oracle:
      source: issue#1423 + fix a1b2c3
      independence: high
      authority: high
    corroborated_by: [type:Money(non-negative), consumer:CheckoutSvc]
    status: confirmed
    cited_by: [tests/unit/test_ledger.py::test_caps_at_subtotal]
```

- Top level: exactly `format` and `claims` (a list; `claims: []` when there are none). No `claim:` wrapper around items.
- Required keys: `unit`, `kind`, `statement`, `oracle` (exactly `source`, `independence`, `authority`), `status`; `id` too in the ledger. Optional: `corroborated_by`, `cited_by` (lists of strings), and `supersedes`. No other keys.
- `supersedes` is a non-empty list of distinct claim ids, each `oc-<slug>-NNNN` with `<slug>` the carrying claim's own module slug. It is written only when non-empty. In `claims/1` it is allowed only on a claim with status `elicited`. In the ledger the carrying claim must be `elicited` or `confirmed`, and every id must name another claim in the same ledger with the same `unit` and status `superseded`.
- Enums: kind `precondition|postcondition|invariant|example|property|error`; independence and authority `high|medium|low`; status `mined|conflicted|elicited|confirmed|unspecified|superseded`.
- Ids are `oc-<module slug>-NNNN` (four or more digits), where the module is the unit's module, and are unique. No two claims share (`unit`, `kind`, `statement`).
- YAML is read with `yaml.safe_load`; tags such as `!!python/object`, and any value that is not the documented mapping, list or scalar type (a date where a string belongs, a list where a string belongs), are violations.
- `claims/1` is the same claim shape with `format: claims/1`, ids forbidden, and status `superseded` forbidden.

### How `merge` writes the ledger

- `merge <path>` reads `mined/<slug of path>.yaml`, whose claims must all lie under `<path>`. For each mined claim, an existing claim with the same (`unit`, `kind`, `statement`):
  - that is `elicited` or `confirmed` stays unchanged, and the mined claim is discarded;
  - that is `mined`, `conflicted`, `unspecified` or `superseded` keeps its id and `cited_by` and takes the mined status, oracle grades and `corroborated_by`.
  Otherwise the mined claim is added with a new id. Existing `mined`, `conflicted` or `unspecified` claims under `<path>` that no mined claim matched become `superseded`.
- `merge <path> --elicited <file>` refuses (exit 2) a `<file>` that does not resolve under `.test-harness/elicited/`. It only adds the staged answers (each `status: elicited`, independence and authority `high`), reading no mined file. An answer equal to a `mined`, `conflicted`, `unspecified` or `superseded` claim upgrades that claim in place; one equal to an `elicited` or `confirmed` claim is skipped.
- A mined claim carrying `supersedes` is refused: only elicited answers retire claims.
- `merge <path>` never changes the status of a claim that a ledger claim lists in `supersedes`, even when a mined claim has the same (`unit`, `kind`, `statement`); that mined claim is discarded.
- **Denials.** Before writing, `merge --elicited` checks the whole staged file and refuses (exit 2, ledger byte-identical, each offending answer as `<file>:<line>`) when an answer's `supersedes` names an id not in the ledger, a claim with another `unit`, an `elicited` or `confirmed` claim, or a claim equal to this or another answer in the file; it also refuses an answer equal to a claim that a ledger claim already lists in `supersedes` (there is no undo).
- **Packet check.** When any answer carries `supersedes`, `merge <path> --elicited` reads the packet `.test-harness/elicitation-<slug of path>.md`, computed from the target, never from the answer; it must resolve under `.test-harness/` and pass `packet/1`. Each such answer's `oracle.source` must be `elicitation-<slug of path>.md#<item>`, where `<item>` equals exactly one item heading's text (both sides stripped of surrounding whitespace; no anchor slugs), and every id it names must be on that item's `Retires:` line. Only ids shown to the human can be retired.
- Then each named claim becomes `superseded` (its id, `cited_by` and other fields kept), and the list is stored on the claim the answer became: the added claim, the claim it upgraded in place, or the existing `elicited` or `confirmed` claim it equals. Stored lists are unions in first-seen order; a list unioned onto an existing claim keeps its own `oracle.source` and grades.
- After a successful `merge --elicited`, each newly superseded claim prints `retired: <claim id> <statement>`, followed by `still cited: <claim id> by <test id>` for each test in its `cited_by` (exit 0). Running the same `merge --elicited` again leaves the ledger byte-identical.
- No claim is ever removed, so no id is ever reused: new ids continue above the highest `NNNN` for their slug.
- Each run writes a temp file, validates it, and only then renames it over the ledger; a failed validation leaves the old ledger and exits 2. A missing ledger counts as empty.
- One writer at a time per project: do not run two `assess` runs on the same project concurrently.

### Coverage

A module is **covered** when some claim covering it has independence `high` or `medium` and status `confirmed` or `elicited`, or is `kind: property` with independence `high` and status `mined`, `confirmed` or `elicited`. Otherwise it is **weak**. Superseded claims never cover, and a Phase 4 assertion may not cite one. With no ledger every module is weak.

## packet/1

File: `.test-harness/elicitation-<slug>.md`, one per target, written by `/test-harness:elicit --target <path>`. It is what the human reads and answers.

```markdown
<!-- test-harness-artifact: packet/1 -->
# Payments

## handler: missing order id
Retires: oc-src__payments__api.py-0003, oc-src__payments__api.py-0005

Does `handler` reject a missing order id with 400? yes / no / correct-it

## rebate cap
Retires: none
```

- The first line is the `packet/1` marker.
- Each item is a `## <item>` heading; item texts (stripped of surrounding whitespace) are unique. Group items with `#` headings only.
- An item's first non-blank line is `Retires: <id>, <id>, ...` (well-formed claim ids, comma-separated) or `Retires: none`: the ledger ids an answer to that item is allowed to retire.
- An item heading is a Markdown level-2 heading: up to three leading spaces and optional closing `#`s, which are not part of the item text.
- Lines inside ```` ``` ```` and `~~~` fences or `<!-- -->` comments are not shown to the human, so they are neither headings nor `Retires:` lines; a fence or comment left open is a violation.

## frozen-net/1

File: `.test-harness/frozen-net.txt`, written by `scripts/freeze-net.sh` (append-only) and `scripts/unfreeze-net.sh`, read by `scripts/net-guard.sh` and `scripts/verify-net.sh`, all through `scripts/frozen_net_manifest.py`. Commit it: verify-net compares it with its copy at the merge base. None of this is a boundary against an agent with a shell; review of the branch diff is. Paths are absolute, so a manifest only verifies in a checkout at the path where it was frozen (a clone elsewhere, such as CI, fails verify-net until the net is re-frozen there); a relative-path format is a planned follow-up.

```text
# format: frozen-net/1
# frozen characterization net — generated 2026-12-18T10:00:00Z
/abs/path/to/tests/test_ledger_characterization.py	3f1a…(64 lowercase hex)
```

- Lines starting with `#` are comments; blank lines are ignored.
- At most one `# format:` line.
- Each entry is `<absolute path><TAB><sha256>`, the sha256 64 lowercase hex digits; no path appears twice; every path lies under the project (the directory holding `.test-harness/`). A path cannot contain a tab or newline.

## assessment/1

Files: `.test-harness/assessments/<slug>.json` and its Markdown twin `.md`, one pair per target, written only by `assess_report.py write <path>`. Same inputs give byte-identical output. A consumer picks the report with the longest target containing its path. Ranks compare only between reports with the same `backlog_sha256`.

```json
{
  "artifacts": {"oracle_ledger": ".test-harness/oracle-ledger.yaml", "risk_backlog": ".test-harness/risk-backlog.md", "seam_map": ".test-harness/seam-maps/src__payments.md"},
  "backlog_sha256": "<64 hex>",
  "format": "assessment/1",
  "head": "<40 hex, or null outside git or before the first commit>",
  "modules": [
    {"coverage": {"by_independence": {"high": 1, "low": 0, "medium": 0},
                  "by_status": {"confirmed": 1, "conflicted": 0, "elicited": 0, "mined": 0, "superseded": 0, "unspecified": 0},
                  "claims": 1, "status": "covered"},
     "module": "src/payments/ledger.py", "rank": 1, "score": 9.4, "wave": 1}
  ],
  "seams": {"by_dependency_class": {"HIDDEN": 1, "IO": 1, "PURE": 1},
            "by_seam_type": {"-": 1, "INJECTABLE": 0, "MODULE-MOCKABLE": 1, "REQUIRES-REFACTOR": 1},
            "enabling_points": ["src/payments/ledger.py::post"], "units": 2},
  "target": "src/payments"
}
```

- Keys exactly as shown; written with sorted keys and two-space indent.
- `seams.units` counts distinct units; `by_dependency_class` and `by_seam_type` count rows (one per collaborator); `enabling_points` is sorted.
- `modules` lists every in-scope backlog module in every wave, sorted by rank. `coverage.claims` counts every covering claim and equals the sum of `by_status`, which has all six statuses; `by_independence` has `high`, `medium`, `low`.
- `artifacts.oracle_ledger` is `null` when there is no ledger yet.
- The Markdown twin starts with the assessment marker and has the sections `## Target`, `## Seams`, `## Risk`, `## Oracle coverage`, `## Artifacts`, in that order.
