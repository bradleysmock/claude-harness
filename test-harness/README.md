# test-harness

A Claude Code plugin for retrofitting a **high-integrity test suite** onto an untested codebase. It encodes a seam-aware, risk-ranked, oracle-grounded, mutation-gated workflow, and enforces its two most important invariants — net immutability and oracle independence — mechanically rather than by prompt.

Full rationale: [`docs/DESIGN.md`](docs/DESIGN.md).

## Why it's built this way

Three ideas drive the design:

- **Generator / Verifier separation.** The model that writes a test is the worst judge of it — the blind spot that produced a weak test reproduces in the self-critique. So tests are written by the `generator` agent and gated by a separate `verifier` agent that **cannot edit code** (`disallowedTools: Write, Edit`). That's no-self-grading enforced at the tool layer, not requested in a prompt.
- **The oracle problem is the real problem.** Correctness assertions must come from a source independent of the code under test. The oracle commands mine that independence from git/bug history, schemas, consumers, and standards, and a Phase 4 assertion is only valid if it cites an oracle whose `independence ≠ low` and whose status is not `superseded`.
- **Mutation score, not coverage, is the binding gate.** Coverage proves a line ran; mutation testing proves a fault in it would be caught.

## Requirements

- Python 3.10 or later
- PyYAML (`pip install pyyaml`), used by `scripts/validate_artifact.py` and `scripts/assess_report.py`

## Install

Local dev, from the repo containing this folder:

```bash
claude --plugin-dir ./test-harness
# then /reload-plugins after edits
```

Or install across machines via the marketplace. Place `marketplace.json` at the **repo root** in `.claude-plugin/marketplace.json` (not in this plugin folder); `owner` and `plugins` are required, and `./test-harness` resolves relative to the repo root:

```json
{
  "name": "claude-harness",
  "owner": { "name": "Bradley" },
  "plugins": [
    { "name": "test-harness", "source": "./test-harness", "version": "0.1.0" }
  ]
}
```

Then, from a local clone (relative `source` only resolves when the marketplace is added via Git or a local path):

```bash
/plugin marketplace add ./                      # or:  <owner>/claude-harness  once pushed to GitHub
/plugin install test-harness@claude-harness
claude plugin validate ./.claude-plugin/marketplace.json   # optional schema check
```

## Workflow (commands are namespaced `/test-harness:`)

Assess a path without writing tests with `/test-harness:assess <path>` (seam map, risk ranking, oracle mining, elicitation where weak, and an assessment report). Run a single module end-to-end with `/test-harness:run-module <path>`, which starts with `assess`, or step through:

| Command | Phase | Gate owner |
|---|---|---|
| `assess` | Discovery only: P0 + P2 + oracle mining → `.test-harness/assessments/` | V → human |
| `seam-map` | P0 · classify deps, seam types, refactor cost | V → human |
| `infra` | P1 · harness + smoke + mutation engine | X |
| `risk-rank` | P2 · churn × blast-radius × defects → waves | V |
| `harvest` → `oracle-extract` → `elicit` | Oracle mining | V + human |
| `characterize` | P3 · records behavior; **freezes the net** | X |
| `unit-tests` | P4 · refactor + sourced assertions | X · V · human |
| `contract-tests` | P5 · lock seams | V |
| `mutation-gate` | P6 · binding adversarial loop | X · V |
| `unfreeze-net` | lead only: remove files from the frozen net, on the base branch | human |
| `quality-audit` | Q1–Q6 two-axis scorecard | V |

## Agents

- **`generator`** (sonnet) — writes analysis and tests under oracle-sourcing discipline.
- **`verifier`** (opus, high effort, worktree isolation, no write tools) — the hardened adversarial critic. To get true independence, point it at a different vendor in your harness config; same-family is a pre-filter, not a guarantee (see `docs/DESIGN.md` → model matrix).

## Mechanical enforcement (the hook)

`hooks/hooks.json` registers a `PreToolUse` guard (`scripts/net-guard.sh`) that **blocks any Write, Edit, MultiEdit or NotebookEdit of a frozen characterization-net file**, in the checkout or in a linked worktree, and of the manifest itself; once a manifest applies, any error is a denial. `scripts/freeze-net.sh` adds the net's files + checksums to `.test-harness/frozen-net.txt` on the main checkout (commit it); it never re-hashes a frozen file. `scripts/verify-net.sh` (run by the mutation gate) fails when a frozen file changed or the manifest differs from its merge-base copy, which catches shell edits. Only the lead unfreezes, with `/test-harness:unfreeze-net` on the base branch.

**Limits.** None of this is a boundary against an agent with a shell: it could rewrite and commit the manifest or run `unfreeze-net.sh` itself. Review of the branch diff remains the control. Manifest paths are absolute, so verify-net passes only in a checkout at the path where the net was frozen. If the guard itself crashes, it denies the edit.

## X-side scripts (deterministic)

| Script | Role |
|---|---|
| `net-guard.sh` | the PreToolUse net-immutability hook |
| `freeze-net.sh` | freeze a characterization net (append-only) |
| `verify-net.sh` | check the frozen net against its merge-base manifest |
| `unfreeze-net.sh` | the lead's removal of frozen files, on the base branch |
| `mutation-diff.sh` | diff-scoped mutation run (Stryker / PIT via Maven / mutmut 2.x), new-code ratchet; fails when nothing is measured |
| `harvest-bugfix.sh` | mine bug-fix + revert commits as high-independence oracles |
| `refactor-probe.sh` | Q4 Tier-1 behavior-preserving probe (warn-only) |

| `validate_artifact.py` | check an artifact against its format; exit 0 / 1 (violations) / 2 |
| `assess_report.py` | `weak`, `write` and `merge`: weak-module selection, the assessment report, the only ledger writer |

Runtime artifacts (ledger, manifests, scorecards) land in `.test-harness/`. Their formats are versioned and documented in [`docs/ARTIFACTS.md`](docs/ARTIFACTS.md).

## Calibration

`kill_target` (0.75), `MAX_ITERS` (4), and the risk weights are placeholders. Run the one-module pilot (`run-module`), capture oracle yield and verifier catch-rate, and set them from data before scaling. See `docs/DESIGN.md` → Build & Pilot Sequence.

## Per-stack work you supply

The static-analysis substrate, the Tier-1 rename codemod (`RENAME_CODEMOD`), engine config (`stryker.config` `thresholds.break` / PIT `<mutationThreshold>`), and issue-tracker tokens for oracle harvesting are stack-specific. The scripts are the harness around them.
