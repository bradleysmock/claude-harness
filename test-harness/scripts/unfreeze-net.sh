#!/usr/bin/env bash
# unfreeze-net.sh <file> [<file> ...]   (ticket 0106; the lead runs it)
# Removes the files from .test-harness/frozen-net.txt and commits the manifest
# alone. Only on the main checkout's base branch (origin's default, else main or
# master), so every later branch starts from the reduced manifest and needs no
# exemption.

set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

if [ "$#" -eq 0 ]; then
  echo "usage: unfreeze-net.sh <file> [...]" >&2
  exit 1
fi

git_dir="$(git rev-parse --absolute-git-dir)"
common_dir="$(git rev-parse --path-format=absolute --git-common-dir)"
if [ "$git_dir" != "$common_dir" ]; then
  echo "unfreeze-net.sh: this is a linked worktree; unfreeze on the main checkout's base branch" >&2
  exit 1
fi
branch="$(git symbolic-ref --quiet --short HEAD || true)"
# The base branch: origin's default branch when known, else main or master.
base="$(git symbolic-ref --quiet --short refs/remotes/origin/HEAD 2>/dev/null || true)"
base="${base#origin/}"
if [ -n "$base" ]; then
  [ "$branch" = "$base" ] || { echo "unfreeze-net.sh: on '${branch:-a detached HEAD}'; unfreeze only on the base branch $base" >&2; exit 1; }
else
  case "$branch" in
    main|master) ;;
    *) echo "unfreeze-net.sh: on '${branch:-a detached HEAD}'; unfreeze only on main or master" >&2; exit 1 ;;
  esac
fi

ROOT="${CLAUDE_PROJECT_DIR:-$(git rev-parse --show-toplevel)}"
MANIFEST="$ROOT/.test-harness/frozen-net.txt"
[ -f "$MANIFEST" ] || { echo "unfreeze-net.sh: no manifest at $MANIFEST" >&2; exit 1; }

python3 "$HERE/frozen_net_manifest.py" remove "$MANIFEST" "$@"
git -C "$ROOT" add -- "$MANIFEST"
git -C "$ROOT" commit -q -m "chore(test-harness): unfreeze $# file(s) from the frozen net" --only -- "$MANIFEST"
echo "Committed the reduced manifest on $branch."
