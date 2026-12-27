"""Git and ledger primitives (ticket 0088).

Every git subprocess the ticket layer runs, the ledger read/write protocol
(parameterized by branch and remote policy), and `push` — the one function every
harness push goes through, so a backend can veto it. Stdlib only.
"""
from __future__ import annotations

import json
import os
import subprocess
import tempfile
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

# ── harness-tickets coordination branch ────────────────────────────────────
# Ticket-number allocation and the coarse lifecycle log live on a dedicated
# orphan branch, never merged into `main`. `ledger.jsonl` is append-only, one
# JSON object per line. origin's ref is the arbiter, so every mutation commits
# AND pushes before returning (§1a push invariant).
#
# NB: a git ref component may not begin with a dot, so the on-disk branch is
# `harness-tickets`, not `.harness-tickets`.
TICKETS_BRANCH = "harness-tickets"
LEDGER_FILE = "ledger.jsonl"


class LedgerReadError(RuntimeError):
    """The ledger exists but cannot be read — never treated as empty."""


class PushVetoed(RuntimeError):
    """A push guard refused the push before anything was sent."""


@dataclass(frozen=True)
class LedgerRef:
    """Which ledger to use. `remote="never"` keeps it local and never pushed."""

    branch: str = TICKETS_BRANCH
    remote: str = "auto"  # "auto" | "never"
    #: Full local ref, when the ledger must live outside `refs/heads`.
    full: str | None = None

    @property
    def local_ref(self) -> str:
        return self.full or f"refs/heads/{self.branch}"

    @property
    def refspec(self) -> str:
        # Explicit so the tracking ref is synced even on a remote with no
        # configured fetch refspec (`git remote add`).
        return f"+refs/heads/{self.branch}:refs/remotes/origin/{self.branch}"


SHARED_LEDGER = LedgerRef()


def git(
    repo: Path,
    *args: str,
    check: bool = True,
    input: str | None = None,
    env: dict[str, str] | None = None,
    timeout: float | None = None,
) -> subprocess.CompletedProcess[str]:
    run_env = None
    if env is not None:
        run_env = {**os.environ, **env}
    proc = subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        text=True,
        check=False,
        input=input,
        env=run_env,
        timeout=timeout,
    )
    if check and proc.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)} failed: {proc.stderr.strip()}")
    return proc


def commit(repo: Path, subject: str, *extra: str) -> None:
    """Make a commit with GPG signing disabled.

    Harness bookkeeping commits are never signed: a per-invocation override that
    leaves the repo's config alone."""
    git(repo, "-c", "commit.gpgsign=false", "commit", "--quiet", "-m", subject, *extra)


#: Seconds a fetch may take (shared with `lib.storage.guard`).
FETCH_TIMEOUT_SECONDS = 20
#: Seconds a ledger push may take before the transaction gives up.
PUSH_TIMEOUT_SECONDS = 60


def has_remote(repo: Path) -> bool:
    """Whether ``origin`` exists. Every fetch and push here targets ``origin``,
    so a repository with only another remote is local (ticket 0103)."""
    return git(repo, "remote", "get-url", "origin", check=False).returncode == 0


# ── the single push function ───────────────────────────────────────────────

PushGuard = Callable[[Path, tuple[str, ...]], None]


def _consult_backend(repo: Path, args: tuple[str, ...]) -> None:
    # Imported here: `lib.storage` is built on this module.
    from lib import storage

    storage.guard_push(repo, args)


def push(
    repo: Path, *args: str, guard: PushGuard | None = None, timeout: float | None = None,
) -> subprocess.CompletedProcess[str]:
    """Push with `args`, after the backend has had its say. Never raises on a
    rejected push; the caller reads the return code."""
    (guard or _consult_backend)(repo, args)
    return git(repo, "push", *args, check=False, timeout=timeout)


def push_current_branch(repo: Path) -> bool:
    """Push HEAD's branch and report whether it is safe to proceed.

    A branch with no upstream falls back to `push -u origin <branch>`. True when
    there is nothing to publish (no remote) or the push succeeded; False only
    when a remote exists and rejected it, so destructive callers can stop."""
    if not has_remote(repo):
        return True
    if push(repo).returncode == 0:
        return True
    branch = git(repo, "rev-parse", "--abbrev-ref", "HEAD", check=False).stdout.strip()
    if branch and branch != "HEAD":
        return push(repo, "-u", "origin", branch).returncode == 0
    return False


# ── ledger access ──────────────────────────────────────────────────────────

def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def parse_ledger(text: str) -> list[dict]:
    """Parse ledger text into events. Blank and unparseable lines are skipped
    (append-only tolerance)."""
    records: list[dict] = []
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(obj, dict):
            records.append(obj)
    return records


def dump_line(event: dict) -> str:
    return json.dumps(event, separators=(",", ":")) + "\n"


def uses_remote(repo: Path, ledger: LedgerRef) -> bool:
    return ledger.remote != "never" and has_remote(repo)


def ledger_ref_name(repo: Path, remote: bool, ledger: LedgerRef = SHARED_LEDGER) -> str | None:
    """The ref to read: origin's when a remote exists (the arbiter), else the
    local branch. None if neither exists."""
    local = ledger.full or ledger.branch
    candidates = [f"origin/{ledger.branch}", local] if remote else [local]
    for ref in candidates:
        proc = git(repo, "rev-parse", "--verify", "--quiet", ref, check=False)
        if proc.returncode == 0:
            return ref
        if proc.returncode != 1:  # 1 is "no such ref"; anything else is a failure
            raise LedgerReadError(f"cannot resolve ledger ref {ref!r}: {proc.stderr.strip()}")
    return None


def show_ledger_text(repo: Path, ref: str) -> str:
    """The ledger at `ref`; "" only when the tree really has no ledger file."""
    listing = git(repo, "ls-tree", ref, "--", f":(top){LEDGER_FILE}", check=False)
    if listing.returncode != 0:
        raise LedgerReadError(f"cannot read ledger tree at {ref}: {listing.stderr.strip()}")
    if not listing.stdout.strip():
        return ""
    try:
        proc = git(repo, "cat-file", "blob", f"{ref}:{LEDGER_FILE}", check=False)
    except UnicodeDecodeError as exc:
        raise LedgerReadError(f"ledger at {ref} is not valid UTF-8") from exc
    if proc.returncode != 0:
        raise LedgerReadError(f"cannot read ledger at {ref}: {proc.stderr.strip()}")
    return proc.stdout


def ledger_read(repo: Path, ledger: LedgerRef = SHARED_LEDGER) -> list[dict]:
    """All ledger events, freshest known source. Does not fetch."""
    ref = ledger_ref_name(repo, uses_remote(repo, ledger), ledger)
    if ref is None:
        return []
    return parse_ledger(show_ledger_text(repo, ref))


def fetch_ledger(
    repo: Path, ledger: LedgerRef = SHARED_LEDGER, *, timeout: float | None = None
) -> bool:
    """Refresh the tracking ref. True on success, or when origin simply has no
    ledger yet; False when origin could not be reached."""
    try:
        proc = git(repo, "fetch", "origin", ledger.refspec, check=False, timeout=timeout)
        if proc.returncode == 0:
            return True
        listing = git(
            repo, "ls-remote", "origin", f"refs/heads/{ledger.branch}",
            check=False, timeout=timeout,
        )
    except subprocess.TimeoutExpired:
        return False
    return listing.returncode == 0 and not listing.stdout.strip()


def create_orphan_ledger(repo: Path, remote: bool, ledger: LedgerRef = SHARED_LEDGER) -> None:
    """Create the orphan ledger branch via plumbing (no working-tree change).
    With a remote it is created on origin, first-writer-wins."""
    blob = git(repo, "hash-object", "-w", "--stdin", input="").stdout.strip()
    tree = git(repo, "mktree", input=f"100644 blob {blob}\t{LEDGER_FILE}\n").stdout.strip()
    sha = git(
        repo, "commit-tree", tree, "-m", "chore(harness-tickets): initialize ledger"
    ).stdout.strip()
    if remote:
        # A rejected push is fine: the fetch below adopts the winner.
        push(repo, "origin", f"{sha}:refs/heads/{ledger.branch}", timeout=PUSH_TIMEOUT_SECONDS)
        git(repo, "fetch", "origin", ledger.refspec, check=False, timeout=FETCH_TIMEOUT_SECONDS)
    else:
        # Empty old value: only if the ref still does not exist.
        git(repo, "update-ref", ledger.local_ref, sha, "", check=False)


def ensure_ledger(repo: Path, *, push: bool = True, ledger: LedgerRef = SHARED_LEDGER) -> None:
    """Guarantee the ledger branch exists. Idempotent."""
    remote = push and uses_remote(repo, ledger)
    try:
        if remote:
            git(repo, "fetch", "origin", ledger.refspec, check=False, timeout=FETCH_TIMEOUT_SECONDS)
        if ledger_ref_name(repo, remote, ledger) is None:
            create_orphan_ledger(repo, remote, ledger)
    except subprocess.TimeoutExpired as exc:
        # git() runs ["git", "-C", repo, <subcommand>, ...]: index 3 names the step.
        raise RuntimeError(f"ensure_ledger: git {exc.cmd[3]} timed out after {exc.timeout}s") from exc


def blob_bytes(repo: Path, spec: str) -> bytes:
    """A blob's exact bytes (`git()` is text-only)."""
    proc = subprocess.run(
        ["git", "-C", str(repo), "cat-file", "blob", spec], capture_output=True, check=False
    )
    if proc.returncode != 0:
        raise RuntimeError(f"cannot read {spec}: {proc.stderr.decode(errors='replace').strip()}")
    return proc.stdout


def _hash_object(repo: Path, content: str | bytes) -> str:
    data = content.encode("utf-8") if isinstance(content, str) else content
    proc = subprocess.run(
        ["git", "-C", str(repo), "hash-object", "-w", "--no-filters", "--stdin"],
        input=data, capture_output=True, check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"git hash-object failed: {proc.stderr.decode(errors='replace')}")
    return proc.stdout.decode("ascii").strip()


def build_tree(
    repo: Path,
    base_sha: str,
    file_updates: dict[str, str] | dict[str, str | bytes | None],
) -> str:
    """`base_sha`'s tree with `file_updates` added/replaced (None removes), using
    a throwaway index. Returns the new tree SHA."""
    index = Path(tempfile.mkdtemp(prefix="harness-tickets-idx-")) / "index"
    env = {"GIT_INDEX_FILE": str(index)}
    top = Path(git(repo, "rev-parse", "--show-toplevel").stdout.strip() or repo)
    try:
        git(repo, "read-tree", base_sha, env=env)
        for path, content in file_updates.items():
            if content is None:
                # Unlike `--cacheinfo`, this path is read relative to the cwd.
                git(top, "update-index", "--force-remove", "--", path, env=env)
                continue
            blob = _hash_object(repo, content)
            git(repo, "update-index", "--add", "--cacheinfo", f"100644,{blob},{path}", env=env)
        return git(repo, "write-tree", env=env).stdout.strip()
    finally:
        if index.exists():
            index.unlink()
        index.parent.rmdir()


def ledger_txn(
    repo: Path,
    mutate,
    *,
    push_remote: bool = True,
    max_retries: int = 5,
    ledger: LedgerRef = SHARED_LEDGER,
    guard: PushGuard | None = None,
):
    """:func:`_ledger_txn`, with a network timeout reported as a RuntimeError."""
    try:
        return _ledger_txn(repo, mutate, push_remote=push_remote, max_retries=max_retries,
                           ledger=ledger, guard=guard)
    except subprocess.TimeoutExpired as exc:
        # git() runs ["git", "-C", repo, <subcommand>, ...]: index 3 names the step.
        raise RuntimeError(f"ledger_txn: git {exc.cmd[3]} timed out after {exc.timeout}s") from exc


def _ledger_txn(
    repo: Path,
    mutate,
    *,
    push_remote: bool = True,
    max_retries: int = 5,
    ledger: LedgerRef = SHARED_LEDGER,
    guard: PushGuard | None = None,
):
    """Run `mutate(records) -> (file_updates, result, subject)` against the ledger
    tree and publish it, via plumbing. Empty `file_updates` is a no-op. `mutate`
    is re-invoked on every retry against the newer ledger."""
    remote = push_remote and uses_remote(repo, ledger)
    delay = 0.02
    for _attempt in range(max_retries + 1):
        if remote:
            git(repo, "fetch", "origin", ledger.refspec, check=False, timeout=FETCH_TIMEOUT_SECONDS)
        if ledger_ref_name(repo, remote, ledger) is None:
            create_orphan_ledger(repo, remote, ledger)
            if remote:
                git(repo, "fetch", "origin", ledger.refspec, check=False, timeout=FETCH_TIMEOUT_SECONDS)
        base_ref = ledger_ref_name(repo, remote, ledger)
        if base_ref is None:
            raise RuntimeError("ledger_txn: harness-tickets ref unavailable")
        base_sha = git(repo, "rev-parse", base_ref).stdout.strip()
        records = parse_ledger(show_ledger_text(repo, base_ref))
        file_updates, result, subject = mutate(records)
        if not file_updates:
            return result
        tree = build_tree(repo, base_sha, file_updates)
        new_sha = git(repo, "commit-tree", tree, "-p", base_sha, "-m", subject).stdout.strip()
        if not remote:
            swapped = git(repo, "update-ref", ledger.local_ref, new_sha, base_sha, check=False)
            if swapped.returncode == 0:
                return result
        elif push(
            repo, "origin", f"{new_sha}:refs/heads/{ledger.branch}", guard=guard,
            timeout=PUSH_TIMEOUT_SECONDS,
        ).returncode == 0:
            git(repo, "fetch", "origin", ledger.refspec, check=False, timeout=FETCH_TIMEOUT_SECONDS)
            return result
        # Rejected: a concurrent writer advanced origin first.
        time.sleep(delay)
        delay = min(delay * 2, 0.5)
    raise RuntimeError(f"ledger_txn exhausted {max_retries} retries")


def _ledger_subject(events: list[dict]) -> str:
    head = events[0]
    event = head.get("event", "event")
    number = head.get("number")
    if isinstance(number, int):
        return f"chore(harness-tickets): {event} {number:04d}"
    return f"chore(harness-tickets): {event}"


def ledger_append(
    repo: Path,
    build,
    *,
    push: bool = True,
    max_retries: int = 5,
    ledger: LedgerRef = SHARED_LEDGER,
    guard: PushGuard | None = None,
):
    """Append events and publish. `build(records) -> (events, result)`; empty
    `events` short-circuits."""

    def mutate(records: list[dict]):
        events, result = build(records)
        if not events:
            return None, result, ""
        # Every line was written by `dump_line`, so re-serializing reproduces
        # the existing bytes; the new events follow.
        text = "".join(dump_line(r) for r in records + events)
        return {LEDGER_FILE: text}, result, _ledger_subject(events)

    return ledger_txn(
        repo, mutate, push_remote=push, max_retries=max_retries, ledger=ledger, guard=guard
    )
