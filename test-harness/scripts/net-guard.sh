#!/usr/bin/env bash
# net-guard.sh — PreToolUse hook (ticket 0106).
# Denies Write/Edit/MultiEdit/NotebookEdit of any file recorded in a
# .test-harness/frozen-net.txt that applies to the target (see net_guard.py).
# Reads the tool-call JSON from stdin; exit 2 (with a stderr reason) denies the
# tool call in Claude Code. Once a manifest is near, every error is a denial.

set -uo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
START="${CLAUDE_PROJECT_DIR:-$PWD}"

# Probe: is a manifest near the project (here, or committed in its git top
# level or, in a linked worktree, the main checkout)? Tracked files only, so
# the probe stays cheap; net_guard.py itself walks up from the target.
near_manifest() {
  local top common main
  [ -f "$START/.test-harness/frozen-net.txt" ] && return 0
  top="$(git -C "$START" rev-parse --show-toplevel 2>/dev/null)" || return 1
  [ -n "$(git -C "$top" ls-files --cached -- ':(glob)**/.test-harness/frozen-net.txt' 2>/dev/null)" ] && return 0
  common="$(git -C "$START" rev-parse --path-format=absolute --git-common-dir 2>/dev/null)" || return 1
  main="$(dirname "$common")"
  [ "$main" != "$top" ] && [ -d "$main" ] || return 1
  [ -n "$(git -C "$main" ls-files --cached -- ':(glob)**/.test-harness/frozen-net.txt' 2>/dev/null)" ]
}

if near_manifest; then
  trap 'exit 2' ERR
  command -v python3 >/dev/null || { echo "BLOCKED by test-harness: python3 is missing; the frozen net cannot be checked" >&2; exit 2; }
  python3 "$HERE/net_guard.py"
  exit 0
fi

# No manifest near the project: the target may still be in another repository.
command -v python3 >/dev/null || exit 0
python3 "$HERE/net_guard.py"
status=$?
[ "$status" -eq 0 ] && exit 0
# 2 is a denial; anything else is a guard that crashed, which fails closed too.
[ "$status" -ne 2 ] && echo "BLOCKED by test-harness: net-guard exited $status unexpectedly" >&2
exit 2
