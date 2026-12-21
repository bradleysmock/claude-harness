#!/usr/bin/env python3
# code-harness/hooks/ticket_commit_guard.py
"""Stop hook: block turn-end if ticket metadata is left uncommitted.

Mirrors stop_full_gate.py's contract: exit 2 + stderr blocks completion. The
orphaned-update bug exists because status edits and their commits were two
separate hand-run steps; this guard makes leaving them uncommitted impossible.

With branch-at-claim, ticket metadata lives in two kinds of checkout: the main
root (`main`'s `.tickets/`) and each active git-listed worktree.
The guard discovers every checkout via `git worktree list` — anchored on the main
root resolved with `git rev-parse --git-common-dir` so it works whether the turn's
cwd is the main root or inside a worktree — and scans `.tickets/` in each. A ticket
dir that is simply absent on `main` (a branch-only ticket) is never flagged: each
checkout's own `git status` only reports files present in that checkout.

No-op when git is unavailable or no checkout has a ticket directory.
"""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path

# The hook runs as a script from `hooks/`; `lib` lives at the plugin root.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from lib import (  # noqa: E402  (must follow the sys.path insert above)
    gate_stamp,
    stop_release,
    storage,
)

HOOK = "ticket_commit_guard"
#: Said with every block: a commit refused by another hook is the lead's call (FR-9).
NO_WORKAROUND = (
    "If another hook blocks the commit, stop and report to the lead; do not work around it."
)

IGNORED = {".tickets/.ticket.lock", ".tickets/.active"}
# Rename-verify steal temps (ticket 0056): transient, almost always removed
# within the same `claim()` call — a prefix rule, not an exact-match value.
IGNORED_STALE_PREFIX = ".tickets/.ticket.lock.stale-"

# The coordination branch (the design's ".harness-tickets"; git ref names cannot
# begin with a dot, so the on-disk branch drops the leading dot).
TICKETS_BRANCH = "harness-tickets"

def _run(root: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "-C", str(root), *args], capture_output=True, text=True, check=False
    )


def _has_remote(root: Path) -> bool:
    return bool(_run(root, "remote").stdout.strip())


def unpushed_ledger_commits(project_root: Path) -> list[str]:
    """Local `harness-tickets` commits not present on `origin/harness-tickets`.

    A locally-appended-but-unpushed ledger mutation reserves nothing (§1a push
    invariant) and races the next writer, so the turn must not end on one. No-op
    when git is unavailable, the branch is absent, or there is no remote at all
    (a local-only ledger is expected — nothing to publish to)."""
    if shutil.which("git") is None:
        return []
    roots = _checkout_roots(project_root)
    if not roots:
        return []
    main_root = roots[0]
    if storage.get_backend(project_root).ledger.remote == "never":
        return []  # a never-pushed ledger must not be asked to be pushed
    if _run(main_root, "rev-parse", "--verify", "--quiet", f"refs/heads/{TICKETS_BRANCH}").returncode != 0:
        return []  # no local coordination branch
    if not _has_remote(main_root):
        return []  # local-only repo: nothing to publish to
    origin_ref = f"refs/remotes/origin/{TICKETS_BRANCH}"
    if _run(main_root, "rev-parse", "--verify", "--quiet", origin_ref).returncode != 0:
        # a local ledger branch with no origin counterpart is entirely unpushed
        rev = _run(main_root, "rev-list", TICKETS_BRANCH)
    else:
        rev = _run(main_root, "rev-list", f"{origin_ref}..{TICKETS_BRANCH}")
    return [line for line in rev.stdout.splitlines() if line.strip()]


def is_tickets_branch_merge(source_ref: str) -> bool:
    """True when `source_ref` names the coordination branch — such a merge into
    `main` must be refused (the orphan branch is never merged)."""
    name = source_ref.strip()
    if name.startswith("refs/heads/"):
        name = name[len("refs/heads/"):]
    if "/" in name:
        name = name.rsplit("/", 1)[1]
    return name == TICKETS_BRANCH


def staged_inflight_ticket_dirs(project_root: Path) -> list[str]:
    """Staged (index) paths under an in-flight ticket directory on the current
    branch — archived tickets are allowed, an in-flight one on a `main` commit is
    not (only delivered ticket docs reach `main`)."""
    if shutil.which("git") is None:
        return []
    return storage.get_backend(project_root).staged_inflight(project_root)


def _checkout_roots(start: Path) -> list[Path]:
    """Return every checkout root for this repo: the main root first, then each
    worktree. Anchored on the main root (via `--git-common-dir`'s parent) so the
    set is identical no matter which checkout `start` points into."""
    common = subprocess.run(
        ["git", "-C", str(start), "rev-parse", "--git-common-dir"],
        capture_output=True, text=True, check=False,
    )
    if common.returncode != 0:
        return []
    git_common = Path(common.stdout.strip())
    if not git_common.is_absolute():
        git_common = Path(start) / git_common
    main_root = git_common.resolve().parent

    listing = subprocess.run(
        ["git", "-C", str(main_root), "worktree", "list", "--porcelain"],
        capture_output=True, text=True, check=False,
    )
    # Resolve every path to one canonical form so identity comparisons and
    # `relative_to` below are sound — `--git-common-dir` returns a resolved path
    # (e.g. /private/var/... on macOS) while the porcelain listing may report the
    # unresolved form (/var/...), which would otherwise alias the main root.
    roots: list[Path] = []
    for line in listing.stdout.splitlines():
        if line.startswith("worktree "):
            root = Path(line[len("worktree "):].strip()).resolve()
            if root not in roots:
                roots.append(root)
    if main_root not in roots:
        roots.insert(0, main_root)
    return roots


def dirty_ticket_files(project_root: Path) -> list[str]:
    if shutil.which("git") is None:
        return []
    roots = _checkout_roots(project_root)
    if not roots:
        return []
    main_root = roots[0]
    backend = storage.get_backend(main_root)
    dirty: list[str] = []
    for root in roots:
        if not root.is_dir():
            continue  # a prunable worktree has nothing to commit
        for path in backend.dirty_state(root):
            if path in IGNORED or path.startswith(IGNORED_STALE_PREFIX):
                continue
            # Prefix worktree findings so the lead can tell which checkout they
            # are in; main-root findings keep their bare path.
            if root == main_root:
                dirty.append(path)
            else:
                try:
                    rel = root.resolve().relative_to(main_root)
                except ValueError:
                    rel = Path(root.name)
                dirty.append(f"{rel}/{path}")
    return dirty


def _uses_harness(project_root: Path) -> bool:
    """Whether any checkout here holds tickets or harness settings."""
    roots = [project_root, *(_checkout_roots(project_root) if shutil.which("git") else [])]
    return any((r / ".tickets").is_dir() or (r / ".harness.toml").is_file() for r in roots)


def _message(project_root: Path) -> str:
    """The block message for this turn; empty when nothing blocks."""
    try:
        storage.check_config(project_root)
        dirty = dirty_ticket_files(project_root)
        unpushed = unpushed_ledger_commits(project_root)
    except storage.StorageError as exc:
        return f"{HOOK} blocked completion — {exc}\n"
    parts: list[str] = []
    if dirty:
        parts.append(
            f"{HOOK} blocked completion — uncommitted ticket metadata:\n\n"
            + "\n".join(f"  {p}" for p in dirty)
            + "\n\nCommit each ticket's metadata before ending the turn "
            "(use `ticket set-status <id> <status>` or `ticket publish <id> --message ...`). "
            + NO_WORKAROUND + "\n"
        )
    if unpushed:
        parts.append(
            f"\n{HOOK} blocked completion — {len(unpushed)} unpushed "
            f"{TICKETS_BRANCH} ledger commit(s):\n\n"
            + "\n".join(f"  {sha}" for sha in unpushed)
            + "\n\nA local-only ledger mutation reserves nothing and races the next "
            "writer. Push harness-tickets to origin before ending the turn. "
            + NO_WORKAROUND + "\n"
        )
    return "".join(parts)


def main() -> int:
    try:
        payload = json.load(sys.stdin)
    except json.JSONDecodeError:
        payload = {}
    if not isinstance(payload, dict):
        payload = {}
    project_root = Path(payload.get("cwd") or Path.cwd())
    session = str(payload.get("session_id") or "") or None
    if not _uses_harness(project_root):
        return 0  # not a harness project: nothing to check
    message = _message(project_root)
    common = gate_stamp.common_dir(project_root) if shutil.which("git") else None
    if not message:
        stop_release.clear(HOOK, session, common)
        return 0
    # A block that repeats unchanged is released (ticket 0099, FR-8): the turn
    # can end, and the commit it asks for is still the lead's to resolve.
    if stop_release.should_block(HOOK, session, message, common):
        sys.stderr.write(message)
        return 2
    sys.stderr.write(
        f"{HOOK}: notice — the same block as last time, released so the turn can end.\n\n"
        + message
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
