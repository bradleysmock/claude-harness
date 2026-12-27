#!/usr/bin/env bash
# verify-net.sh [base_ref]   (ticket 0106)
# Fails (exit 1) when a frozen file is missing or changed, or when a manifest
# differs from the copy committed at merge-base(base_ref, HEAD). In a linked
# worktree, entries are checked in the worktree. Exit 3: base_ref unusable.
# With no manifest in history or the working tree it prints a notice and exits 0.

set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
exec python3 "$HERE/frozen_net_manifest.py" verify "${1:-origin/main}"
