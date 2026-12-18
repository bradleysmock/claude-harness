---
description: "Phase 2 — rank modules into risk waves using git churn, blast radius, complexity, and defect density. Never deprioritize high-risk-but-hard-to-test code."
argument-hint: "(no argument: always ranks the whole project root)"
---

# Phase 2 · Risk ranking

Use the **generator** agent with the git history of the whole project root (`${CLAUDE_PROJECT_DIR:-$PWD}`) as objective data — run the commands, do not estimate. Always rank the whole root, never a sub-path, so ranks and waves compare across assessed targets.

Per module compute: CHURN (`git log --numstat --since`), BLAST RADIUS (fan-in from the import graph), COMPLEXITY (a language analyzer), DEFECT SIGNAL (density of fix/bug/hotfix/revert commits). Score ≈ normalize, weight `churn × blast_radius` up, complexity and defect signal as multipliers. Backlog modules must not nest: no module may lie under another.

**Seam cost** comes from the seam maps, never from judgment: read every `.test-harness/seam-maps/*.md`; a module's seam cost is the highest `refactor cost` over the rows covering it in the most specific seam map whose target covers it, or `unknown` when none does. `assess_report.py weak` recomputes it right after this step (in `assess`) and stops on a mismatch, printing the value the seam maps give.

**Format:** write `risk-backlog/1` exactly as `${CLAUDE_PLUGIN_ROOT}/docs/ARTIFACTS.md` defines it to `.test-harness/risk-backlog.md`: first line `<!-- test-harness-artifact: risk-backlog/1 -->`, then `## Wave 1`, `## Wave 2`, `## Wave 3`, each with the table `| rank | module | score | churn | blast radius | complexity | defect signal | seam cost |` (header even when empty). Ranks 1..N across waves; modules in root-relative module form.
- Wave 1 = high-risk + low seam cost (`none|low`) — fast wins
- Wave 2 = high-risk + high seam cost (`medium|high|unknown`; an unknown cost ranks as high) — **refactor-then-test, never skip**
- Wave 3 = the long tail

**Hard constraint:** do not deprioritize a module because its seam cost is high. High-risk + hard-to-test is the most important quadrant.

**Validate:** run `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/validate_artifact.py" risk-backlog .test-harness/risk-backlog.md` and fix every reported line until it exits 0.

**Gate:** invoke the **verifier** to sanity-check the ranking — if a module everyone fears ranks low, the weighting or the git filter is wrong.
