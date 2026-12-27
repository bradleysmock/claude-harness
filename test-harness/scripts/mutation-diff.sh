#!/usr/bin/env bash
# mutation-diff.sh <target> [base_ref]   (ticket 0106)
# Diff-scoped mutation testing: mutate only the files changed under <target>
# since merge-base(base_ref, HEAD), committed or not, plus untracked ones, and
# gate on their score against KILL_TARGET (a percentage, default 75).
#
# Exit 0: the score meets the target, or nothing under <target> changed.
# Exit 1: below target, zero mutants for changed source, an unreadable report,
#         or the frozen net failed verify-net.sh.
# Exit 3: <target> or base_ref unusable, or changed source of a language whose
#         engine is not set up (Gradle-only projects are not supported).
# Each language with changed source (test files excluded) is measured on its own.
# Engines: mutmut 2.x (Python), Stryker (JS/TS), PIT via Maven (JVM).

set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
TARGET="${1:-}"
BASE_REF="${2:-origin/main}"
KILL_TARGET="${KILL_TARGET:-75}"

[ -n "$TARGET" ] || { echo "usage: mutation-diff.sh <target> [base_ref]" >&2; exit 3; }
[ -e "$TARGET" ] || { echo "mutation-diff.sh: target $TARGET does not exist" >&2; exit 3; }
if ! git rev-parse --verify --quiet "${BASE_REF}^{commit}" >/dev/null; then
  echo "mutation-diff.sh: base ref $BASE_REF does not resolve (fetch it, or pass another base ref)" >&2
  exit 3
fi
MERGE_BASE="$(git merge-base "$BASE_REF" HEAD)" || { echo "mutation-diff.sh: $BASE_REF and HEAD share no history" >&2; exit 3; }

# The frozen net must hold before its score means anything.
bash "$HERE/verify-net.sh" "$BASE_REF" || { echo "Mutation gate FAILED: the frozen net does not verify" >&2; exit 1; }

# Changed files under the target, relative to the current directory.
CHANGED="$( { git diff --name-only --relative --diff-filter=d "$MERGE_BASE" -- "$TARGET"
             git ls-files --others --exclude-standard -- "$TARGET"; } | sort -u )"

REPORT_DIR="$(mktemp -d)"
trap 'rm -rf "$REPORT_DIR"' EXIT

# Changed source per engine, without test files: mutating a test only makes
# survivors no test can kill.
PY_SOURCES="$(printf '%s\n' "$CHANGED" | grep -E '\.py$' \
  | grep -Ev '(^|/)(tests?/|test_[^/]*\.py$|[^/]*_test\.py$|conftest\.py$)' || true)"
JS_SOURCES="$(printf '%s\n' "$CHANGED" | grep -E '\.(js|jsx|ts|tsx|mjs|cjs)$' \
  | grep -Ev '(^|/)(__tests__|tests?)/|\.(spec|test)\.[a-z]+$' || true)"
JVM_CLASSES="$(printf '%s\n' "$CHANGED" | python3 "$HERE/mutation_score.py" --pit-classes)"

if [ -z "$PY_SOURCES$JS_SOURCES$JVM_CLASSES" ]; then
  echo "No mutable changes under $TARGET."
  exit 0
fi

# Every language with changed source must be measured; one that cannot be is
# never a pass.
failed=0
if [ -n "$PY_SOURCES" ]; then
  [ -f pyproject.toml ] || [ -f setup.cfg ] || { echo "mutation-diff.sh: changed Python source but no pyproject.toml or setup.cfg" >&2; exit 3; }
  PY_PATHS="$(printf '%s\n' "$PY_SOURCES" | paste -sd, -)"
  echo "→ mutmut 2.x (Python) on: $PY_PATHS"
  # mutmut 2.x's exit status is a bit field: 1 is a fatal error, 2/4/8 report
  # survivors, timeouts and suspicious mutants. A fatal error must not let a
  # cache from an earlier run be scored.
  status=0
  mutmut run --paths-to-mutate "$PY_PATHS" || status=$?
  if [ $((status & 1)) -ne 0 ]; then echo "Mutation gate FAILED: mutmut run failed (exit $status)" >&2; exit 1; fi
  mutmut junitxml --untested-policy=failure --suspicious-policy=failure > "$REPORT_DIR/mutmut.xml" \
    || { echo "Mutation gate FAILED: mutmut junitxml failed" >&2; exit 1; }
  python3 "$HERE/mutation_score.py" mutmut "$REPORT_DIR/mutmut.xml" "$KILL_TARGET" --files "$PY_PATHS" || failed=1
fi
if [ -n "$JS_SOURCES" ]; then
  [ -f package.json ] || { echo "mutation-diff.sh: changed JS/TS source but no package.json" >&2; exit 3; }
  REPORT="reports/mutation/mutation.json"   # Stryker's json reporter default
  rm -f "$REPORT"
  JS_PATHS="$(printf '%s\n' "$JS_SOURCES" | paste -sd, -)"
  echo "→ Stryker (JS/TS) on: $JS_PATHS"
  npx stryker run --mutate "$JS_PATHS" --reporters json,clear-text || true
  python3 "$HERE/mutation_score.py" stryker "$REPORT" "$KILL_TARGET" || failed=1
fi
if [ -n "$JVM_CLASSES" ]; then
  if [ ! -f pom.xml ]; then
    if ls build.gradle* >/dev/null 2>&1; then
      echo "mutation-diff.sh: Gradle-only projects are not supported; run PIT's Gradle plugin by hand" >&2
    else
      echo "mutation-diff.sh: changed JVM source but no pom.xml" >&2
    fi
    exit 3
  fi
  echo "→ PIT (JVM) on: $JVM_CLASSES"
  mvn -q org.pitest:pitest-maven:mutationCoverage -DtargetClasses="$JVM_CLASSES" \
    -DoutputFormats=XML -DtimestampedReports=false -DreportsDirectory="$REPORT_DIR" || true
  python3 "$HERE/mutation_score.py" pit "$REPORT_DIR/mutations.xml" "$KILL_TARGET" || failed=1
fi
exit "$failed"
