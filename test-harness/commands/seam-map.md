---
description: "Phase 0 — build a seam map for a module: classify dependencies, seam types, and refactor cost; gate with the verifier."
argument-hint: "<module path>"
---

# Phase 0 · Seam map — `$ARGUMENTS`

Use the **generator** agent. Do NOT write tests. Produce a seam map for the unit(s) at `$ARGUMENTS`.

For each public unit:
1. List every collaborator and classify it: PURE, IO (network, fs, db, clock, randomness, env, global state), or HIDDEN (static/singleton/ambient/implicit construction).
2. For each non-pure collaborator give the substitution mechanism and refactor cost: INJECTABLE (none), MODULE-MOCKABLE (low), or REQUIRES-REFACTOR (medium/high — describe the change).
3. Flag ENABLING POINTS: single refactors that unlock testing for many units at once.

**Format:** write the map in format `seam-map/1` exactly as `${CLAUDE_PLUGIN_ROOT}/docs/ARTIFACTS.md` defines it: first line `<!-- test-harness-artifact: seam-map/1 -->`, then `Target: <module>`, then one table `| unit | collaborator | dependency class | seam type | substitution | refactor cost | enabling point |` with one row per (unit, collaborator). Paths are relative to the project root (`${CLAUDE_PROJECT_DIR:-$PWD}`, the directory holding `.test-harness/`), in module form (no `./`, no trailing `/`, `.` for the root); units are `<module>::<symbol>`. After the table you may list the language-idiomatic seam techniques available here.

Write it to `.test-harness/seam-maps/<slug>.md`, where the slug is the module with each `/` replaced by `__` (`_root` for `.`). If that file exists and its `Target:` names a different module, stop and report the collision; never overwrite it.

**Validate:** run `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/validate_artifact.py" seam-map .test-harness/seam-maps/<slug>.md`. On a non-zero exit, fix every reported line and validate again; never ask for sign-off on a map that fails validation.

**Gate:** invoke the **verifier** agent to challenge every "no-refactor" claim and confirm nothing side-effecting was misfiled as pure. Then ask the human to sign off before Phase 1.
