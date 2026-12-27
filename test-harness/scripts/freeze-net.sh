#!/usr/bin/env bash
# freeze-net.sh <file-or-glob> [<file-or-glob> ...]
# Adds the characterization-net files and their sha256 to
# .test-harness/frozen-net.txt (format frozen-net/1, docs/ARTIFACTS.md), keeping
# what is already frozen. After this, net-guard.sh blocks file-tool edits to them
# and verify-net.sh fails the mutation gate if they change (ticket 0106).
#
# Refuses: a linked worktree (freeze on the main checkout), a manifest git
# ignores (it needs a committed anchor), a path outside the project root or
# containing a tab or newline, a pattern matching nothing, and re-freezing a
# frozen file whose content changed. Commit the manifest afterwards.

set -euo pipefail
shopt -s nullglob

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

if [ "$#" -eq 0 ]; then
  echo "usage: freeze-net.sh <test-file-or-glob> [...]" >&2
  exit 1
fi

git_dir="$(git rev-parse --absolute-git-dir 2>/dev/null || true)"
common_dir="$(git rev-parse --path-format=absolute --git-common-dir 2>/dev/null || true)"
if [ -n "$git_dir" ] && [ "$git_dir" != "$common_dir" ]; then
  echo "freeze-net.sh: this is a linked worktree; freeze the net on the main checkout" >&2
  exit 1
fi

ROOT="${CLAUDE_PROJECT_DIR:-$(git rev-parse --show-toplevel 2>/dev/null || pwd)}"
MANIFEST="$ROOT/.test-harness/frozen-net.txt"
mkdir -p "$ROOT/.test-harness"

if git -C "$ROOT" check-ignore -q "$MANIFEST" 2>/dev/null; then
  echo "freeze-net.sh: git ignores $MANIFEST; it must be committed to anchor the net" >&2
  exit 1
fi

files=()
for pat in "$@"; do
  # Glob without word splitting, so a path with a space stays one path.
  IFS=
  # shellcheck disable=SC2206  # the pattern must glob; IFS= keeps spaces intact
  matches=( $pat )
  unset IFS
  if [ "${#matches[@]}" -eq 0 ]; then
    echo "freeze-net.sh: nothing matches $pat" >&2
    exit 1
  fi
  # Every match goes to the parser, which refuses anything that is not a file.
  files+=("${matches[@]}")
done

python3 "$HERE/frozen_net_manifest.py" freeze "$ROOT" "$MANIFEST" "${files[@]}"

README="$ROOT/.test-harness/README.txt"
if [ ! -f "$README" ]; then
  cat > "$README" <<'TXT'
frozen-net.txt lists the frozen characterization net: files test-harness must
not change. Commit it: verify-net.sh and the mutation gate compare it with the
copy committed at the merge base, and a branch cannot change it. Unfreeze a
file with /test-harness:unfreeze-net on the base branch. None of this stops an
agent with a shell; review of the branch diff is the control.
TXT
fi
echo "Commit $MANIFEST (and $README) on the base branch."
