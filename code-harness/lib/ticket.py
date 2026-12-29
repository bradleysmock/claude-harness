# code-harness/lib/ticket.py
"""Ticket state operations: number claiming, status transitions, owner.

Centralizes the git-backed ticket bookkeeping the markdown commands used to
inline by hand. Every mutation does its own scoped commit so ticket metadata
is never left uncommitted (the orphaned-update bug this module exists to kill).

Stdlib only. subprocess always called with argument lists.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
import time
from collections.abc import Iterable
from datetime import date
from pathlib import Path
from typing import NoReturn

# `bin/` and the command documents run this file as a script, where sys.path[0]
# is `lib/` rather than the plugin root that `lib.worktrees` is imported from.
if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from lib import (  # noqa: E402  (must follow the sys.path insert above)
    audit,
    gate_stamp,
    gitio,
    ledger_events,
    retired_tests,
    review_loop,
    settings,
    storage,
    ticket_cli,
    trusted_root,
    worktrees,
)
from lib.gitio import (  # noqa: E402  (same)
    TICKETS_BRANCH,
    git,
)
from lib.storage import layout  # noqa: E402  (same)
from lib.storage.base import InvalidIdentifier, StorageError, check_ident  # noqa: E402  (same)

LEDGER_FILE = gitio.LEDGER_FILE

# ── local same-machine claim lock (.tickets/.ticket.lock) ──────────────────
# Guards `claim()`'s number-scan-through-branch-creation critical section
# against concurrent same-machine claims (concurrent autopilots are routine);
# the ledger's push-first-wins race remains the cross-machine arbiter. Path
# and `pid:epoch` content format are unchanged from the prior hand-run Bash
# protocol — only the acquire/steal/heartbeat/release logic moved into Python.
#: Older than any claim transaction can take (fetch + push + fetch, with
#: gitio's timeouts), so a live claim's lock is never stolen as stale.
_LOCK_STALE_SECONDS = 180
_LOCK_LIVE_RETRIES = 5
_LOCK_SLEEP_SECONDS = 2
_LOCK_MAX_ITERATIONS = 25


def find_tickets_root(start: Path) -> Path:
    cur = start.resolve()
    for candidate in (cur, *cur.parents):
        if layout.tickets_root(candidate).is_dir():
            return layout.tickets_root(candidate)
    raise FileNotFoundError(f"no .tickets/ found at or above {start}")


def _backend(repo: Path) -> storage.TicketStorage:
    return storage.get_backend(repo)


def _ticket_number(dir_name: str) -> int | None:
    head = dir_name[:4]
    return int(head) if head.isdigit() else None


def next_number(repo: Path) -> int:
    """The next free number: one more than any ledger claim, ticket branch or
    ticket directory holds (ticket 0103, FR-2). Does not fetch."""
    return _next_number(ledger_read(repo), _held_numbers(repo))


def fetch_holders(repo: Path) -> bool:
    """Refresh the ledger and origin's `ticket/*` branches; True without origin
    or on success, False when a fetch failed (ticket 0103, FR-3)."""
    if not gitio.has_remote(repo):
        return True
    ok = _backend(repo).ledger_fetch(repo)
    try:
        fetched = git(repo, "fetch", "-q", "origin",
                      "+refs/heads/ticket/*:refs/remotes/origin/ticket/*",
                      check=False, timeout=gitio.FETCH_TIMEOUT_SECONDS)
    except subprocess.TimeoutExpired:
        return False
    return ok and fetched.returncode == 0


def format_number(n: int) -> str:
    return f"{n:04d}"


def parse_status(status_md: Path) -> dict[str, str]:
    return layout.parse_fields(status_md.read_text(encoding="utf-8"))


def owner(repo: Path) -> str:
    proc = git(repo, "config", "user.email", check=False)
    return proc.stdout.strip()


def resolve_ticket_dir(tickets_root: Path, ident: str) -> Path:
    project = tickets_root.parent
    ref = _backend(project).find(project, ident)
    if ref is None:
        raise FileNotFoundError(f"no ticket directory for {ident!r}")
    return ref.path


def set_status(repo: Path, ident: str, new_status: str, *, push: bool = False) -> str:
    return _backend(repo).set_status(repo, ident, new_status, push=push)


def _next_number(records: list[dict], held: Iterable[int] = ()) -> int:
    """One more than the largest ledger claim or other holder (ticket 0103, FR-2)."""
    claims = [
        r["number"]
        for r in records
        if r.get("event") == "claim" and isinstance(r.get("number"), int)
    ]
    numbers = [*claims, *held]
    return (max(numbers) + 1) if numbers else 1


_HELD = re.compile(r"([0-9]{4})-")
#: Where ticket directories live under a tickets root, besides the root itself.
_HOLDER_BASES = (
    (), (layout.COMPLETED,), ("cancelled",), ("abandoned",),
    (layout.LOCAL,), (layout.GITHUB,),
    *((backend, folder) for backend in (layout.LOCAL, layout.GITHUB)
      for folder in (layout.COMPLETED, "cancelled", "abandoned")),
)


def _held_number(name: str) -> int | None:
    """The number a branch or directory name holds: a leading `NNNN-` only."""
    match = _HELD.match(name)
    return int(match.group(1)) if match else None


def _held_numbers(repo: Path) -> set[int]:
    """Numbers held outside the ledger: `ticket/NNNN-*` branches (local and
    origin's) and `NNNN-*` ticket directories under the main checkout."""
    held: set[int] = set()
    refs = git(repo, "for-each-ref", "--format=%(refname)", "refs/heads/ticket/",
               "refs/remotes/origin/ticket/").stdout.split()  # a failure raises: never guess
    for ref in refs:
        number = _held_number(ref.rsplit("/ticket/", 1)[-1])
        if number is not None:
            held.add(number)
    root = layout.tickets_root(storage.guard.main_dir(repo))
    for base in _HOLDER_BASES:
        directory = root.joinpath(*base)
        try:
            names = [entry.name for entry in directory.iterdir() if entry.is_dir()]
        except OSError:
            continue
        held.update(n for n in map(_held_number, names) if n is not None)
    return held


# ── ledger (the backend owns where it lives) ───────────────────────────────

def ledger_read(repo: Path) -> list[dict]:
    """All ledger events, freshest known source. Does not fetch."""
    return _backend(repo).ledger_read(repo)


def ensure_tickets_branch(repo: Path, *, push: bool = True) -> None:
    _backend(repo).ensure_ledger(repo, push=push)


def ledger_append(repo: Path, build, *, push: bool = True, max_retries: int = 5):
    return _backend(repo).ledger_append(repo, build, push=push, max_retries=max_retries)


def _project_offset(repo: Path) -> Path:
    """Relative path from the git top-level down to `repo` — Path('.') when
    `repo` IS the top-level (the flat-repo case), or the offset (e.g.
    `code-harness`) when `repo` is a subdirectory of a larger checkout.
    A `git worktree add` always checks out the WHOLE repo, so a worktree's
    real ticket dir sits `<offset>` deeper than `repo`'s own `.tickets/` —
    see `_worktree_ticket_dir`, the single join point every call site below
    goes through instead of re-deriving this by hand."""
    result = git(repo, "rev-parse", "--show-toplevel", check=False)
    if result.returncode != 0:
        raise RuntimeError(
            f"_project_offset: git rev-parse --show-toplevel failed for {repo}: "
            f"{result.stderr.strip()}"
        )
    toplevel = Path(result.stdout.strip())
    try:
        return repo.resolve().relative_to(toplevel.resolve())
    except ValueError as exc:
        raise RuntimeError(
            f"_project_offset: {repo} is not inside git top-level {toplevel}"
        ) from exc


def _join_ticket_dir(worktree: Path, offset: Path, slug: str) -> Path:
    """`slug`'s directory inside `worktree` for a precomputed project `offset`
    (`list_tickets` hoists the offset once, NFR-2)."""
    return layout.join_ticket_dir(worktree, offset, slug)


def _worktree_ticket_dir(repo: Path, worktree: Path, slug: str) -> Path:
    return _join_ticket_dir(worktree, _project_offset(repo), slug)


def _stub_text(number_str: str, slug: str, title: str, who: str) -> str:
    return (
        f"status: claimed\nticket: {number_str}\ntitle: {title}\n"
        f"branch: ticket/{number_str}-{slug}\nowner: {who}\n"
        f"source: local\nexternal_id:\nupdated: {date.today().isoformat()}\n"
    )


def _create_branch_and_worktree(
    repo: Path, full_slug: str, slug: str, title: str, who: str, *, push: bool
) -> None:
    """Called only AFTER the winning ledger claim push (create-after-push), so a
    renumber-on-reject never orphans a branch. Idempotent."""
    stub = _stub_text(full_slug[:4], slug, title, who)
    _backend(repo).materialize_claim(repo, full_slug, stub, push=push)


def _lock_path(tickets_root: Path) -> Path:
    """The legacy per-checkout lock, `<tickets root>/.ticket.lock`."""
    return tickets_root / ".ticket.lock"


def _shared_lock_path(repo: Path) -> Path | None:
    """The repository-wide lock in the git common directory (ticket 0103, FR-4);
    None outside git."""
    common = gate_stamp.common_dir(repo)
    return None if common is None else common / "harness" / "ticket.lock"


def _claim_locks(repo: Path) -> list[Path]:
    """The locks a claim holds, in acquisition order: the shared lock, then the
    legacy one. Holding both keeps a session still running older code, which
    takes only the legacy lock, excluded during the transition."""
    legacy = _lock_path(layout.tickets_root(repo))
    shared = _shared_lock_path(repo)
    return [legacy] if shared is None else [shared, legacy]


def _parse_lock_content(text: str) -> tuple[int, int] | None:
    """Parse `pid:epoch` lock content. Returns None for anything malformed —
    a non-integer field or a non-positive pid — which must never reach
    `os.kill`."""
    pid_str, _, epoch_str = text.partition(":")
    try:
        pid, epoch = int(pid_str), int(epoch_str)
    except ValueError:
        return None
    if pid <= 0:
        return None
    return pid, epoch


def _pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _lock_is_stale(parsed: tuple[int, int]) -> bool:
    pid, epoch = parsed
    return (int(time.time()) - epoch > _LOCK_STALE_SECONDS) or not _pid_alive(pid)


def _lock_capture(lock: Path, expected: str) -> bool:
    """Rename-verify steal/release primitive shared by the acquire loop and
    `_release_ticket_lock`. Renames *lock* to a per-own-pid temp and re-reads
    it: if the temp's content still matches *expected*, the capture succeeded
    (unlink the temp, return True) — the caller may proceed as if the lock
    were removed. If it differs, a fresh lock was recreated between the
    caller's observation and this rename; restore it non-clobberingly
    (`os.link` the temp back, `FileExistsError` means a third process's lock
    already occupies the path — just drop the temp) and report failure so the
    caller treats the lock as live rather than double-acquiring. A
    `FileNotFoundError` at the rename or the re-read means the lock/temp
    vanished under us — also a failed capture."""
    temp = lock.with_name(f"{lock.name}.stale-{os.getpid()}")
    try:
        os.rename(lock, temp)
    except FileNotFoundError:
        return False
    try:
        observed = temp.read_text(encoding="utf-8")
    except FileNotFoundError:
        return False
    if observed == expected:
        temp.unlink(missing_ok=True)
        return True
    try:
        os.link(temp, lock)
    except FileExistsError:
        pass  # a third process's lock already occupies the path
    temp.unlink(missing_ok=True)
    return False


def _reap_stale_lock_temps(lock: Path) -> None:
    """Self-heal orphaned `<lock>.stale-<pid>` temps beside *lock* (left by a
    process killed mid-steal). A temp whose FILENAME-suffix pid is still alive is
    owned by a running steal-in-progress and is left untouched. Otherwise: if
    its content's pid is alive, restore the content to *lock* non-clobberingly
    (skipped if a live lock already occupies the path); either way, the temp
    itself is removed."""
    for temp in lock.parent.glob(f"{lock.name}.stale-*"):
        suffix = temp.name.rsplit("-", 1)[-1]
        try:
            filename_pid = int(suffix)
        except ValueError:
            filename_pid = None
        if filename_pid is not None and filename_pid > 0 and _pid_alive(filename_pid):
            continue
        try:
            content = temp.read_text(encoding="utf-8")
        except OSError:
            continue
        parsed = _parse_lock_content(content)
        if parsed is not None and _pid_alive(parsed[0]) and not lock.exists():
            try:
                os.link(temp, lock)
            except FileExistsError:
                pass
        temp.unlink(missing_ok=True)


def _lock_timeout_error(lock: Path, raw_content: str) -> RuntimeError:
    parsed = _parse_lock_content(raw_content) if raw_content else None
    holder = f"pid {parsed[0]}" if parsed is not None else f"unknown holder (raw content: {raw_content!r})"
    return RuntimeError(f"timed out acquiring {lock} — held by {holder}")


def _acquire_ticket_lock(lock: Path) -> None:
    """Atomically acquire *lock* (`O_CREAT|O_EXCL`), stealing
    a stale lock via the rename-verify primitive and retrying a live one up to
    `_LOCK_LIVE_RETRIES` times. A whole-loop ceiling of `_LOCK_MAX_ITERATIONS`
    bounds every path (steal attempts and live-retry sleeps combined) so an
    adversarial re-steal loop cannot spin forever."""
    lock.parent.mkdir(parents=True, exist_ok=True)
    live_retries = 0
    last_observed = ""
    for _iteration in range(_LOCK_MAX_ITERATIONS):
        _reap_stale_lock_temps(lock)
        try:
            fd = os.open(str(lock), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError:
            pass
        else:
            with os.fdopen(fd, "w") as f:
                f.write(f"{os.getpid()}:{int(time.time())}")
            return
        try:
            last_observed = lock.read_text(encoding="utf-8")
        except FileNotFoundError:
            continue  # vanished mid-read — retry O_EXCL immediately
        parsed = _parse_lock_content(last_observed)
        if parsed is None or _lock_is_stale(parsed):
            if _lock_capture(lock, last_observed):
                continue  # lock is gone — retry O_EXCL immediately
            # a rename-verify race: someone else already resolved it this round
        live_retries += 1
        if live_retries > _LOCK_LIVE_RETRIES:
            raise _lock_timeout_error(lock, last_observed)
        time.sleep(_LOCK_SLEEP_SECONDS)
    raise _lock_timeout_error(lock, last_observed)


def _release_ticket_lock(lock: Path) -> None:
    """Never raises — called from `finally`, so it can never mask a primary
    exception. A missing lock or a read error is a no-op (leaves the lock in
    place); ownership is checked via the same rename-verify primitive as
    steal, so a foreign lock (one this process no longer owns) is left
    untouched."""
    try:
        current = lock.read_text(encoding="utf-8")
    except OSError:
        return
    parsed = _parse_lock_content(current)
    if parsed is not None and parsed[0] == os.getpid():
        _lock_capture(lock, current)


def _heartbeat_ticket_lock(lock: Path) -> bool:
    """Refresh the lock's epoch if this process still owns it; called once per
    `_tickets_txn` retry/renumber iteration from `claim()`'s `build()`
    closure. Returns False (and warns to stderr) the moment ownership is lost
    — a missing lock or a foreign pid — so the caller stops heartbeating and
    the final release still runs but leaves alone a lock another pid now holds."""
    try:
        current = lock.read_text(encoding="utf-8")
    except FileNotFoundError:
        print(f"warning: {lock} vanished during heartbeat — lock ownership lost", file=sys.stderr)
        return False
    parsed = _parse_lock_content(current)
    if parsed is None or parsed[0] != os.getpid():
        print(
            f"warning: {lock} is no longer owned by this process (a successor "
            "holds it) — stopping heartbeat and skipping release",
            file=sys.stderr,
        )
        return False
    lock.write_text(f"{os.getpid()}:{int(time.time())}", encoding="utf-8")
    return True


class _LockOwnershipLost(RuntimeError):
    """Raised by `claim()`'s `build()` closure when heartbeat detects the lock
    was stolen mid-claim. Fail-closed: in a local-only repo (no remote) the
    ledger's `update-ref` has no compare-and-swap, so letting `build()` return
    a claim event anyway would let a second, now-concurrent claimant silently
    lose its update — exactly the double-claim bug this lock exists to
    prevent. Aborting before any ledger write is cheap and self-contained;
    `claim()`'s `finally` still releases, and `_release_ticket_lock` leaves
    alone any lock another pid now holds, so the successor's lock is never touched."""


class ClaimFailed(RuntimeError):
    """A claim won its number but could not finish; the number was abandoned
    (ticket 0103, FR-5)."""


def claim(
    repo: Path, slug: str, title: str, *, push_ledger: bool = True, push_branch: bool = False,
    push: bool | None = None, max_retries: int = 5,
) -> str:
    """Claim the next ticket number on `.harness-tickets` and open its branch.

    The number-allocation arbiter is the `claim` line in the ledger (not a `main`
    commit): append `claim`, commit + push `.harness-tickets` first-wins; on a
    rejected push, renumber against the newer ledger and retry (§1a). Only AFTER
    the winning push do we create the branch/worktree and write the `claimed`
    stub. **No `main` commit.**

    Ticket 0103: the ledger is pushed by default and the ticket branch is not
    (`push=` sets both, for older callers). The number also skips any held by a
    `ticket/NNNN-*` branch or a ticket directory. The claim holds the
    repository-wide lock (plus the legacy per-checkout one). If anything after
    the ledger append fails, the claim is undone, its number is recorded as
    abandoned, and :class:`ClaimFailed` is raised.

    Raises `_LockOwnershipLost` if a heartbeat detects that a successor has
    stolen a lock — this aborts before any ledger write."""
    if push is not None:
        push_ledger = push_branch = push
    check_ident(f"0000-{slug}")  # the slug becomes a path and a branch name
    if "\n" in title or "\r" in title:
        raise InvalidIdentifier("a ticket title must be one line")
    who = owner(repo)
    worktrees.relative_root(repo)  # a bad worktree setting fails before any ledger write
    ensure_tickets_branch(repo, push=push_ledger)
    if push_ledger:
        fetch_holders(repo)  # best effort: the ledger transaction fetches it again

    locks = _acquire_claim_locks(repo)
    owned = True

    def heartbeat() -> None:
        nonlocal owned
        if owned and not all(_heartbeat_ticket_lock(lock) for lock in locks):
            owned = False
        if not owned:
            raise _LockOwnershipLost(
                f"claim() aborted: lock ownership of {', '.join(map(str, locks))} "
                "was lost mid-claim (a successor now holds it)"
            )

    held = _held_numbers(repo)
    attempted: dict = {}

    def build(records: list[dict]) -> tuple[list[dict], str]:
        heartbeat()
        number = _next_number(records, held)
        full = f"{format_number(number)}-{slug}"
        event = {
            "event": "claim",
            "number": number,
            "slug": slug,
            "title": title,
            "owner": who,
            "branch": f"ticket/{full}",
            "ts": gitio.now(),
        }
        attempted.clear()
        attempted.update(event)
        return [event], full

    try:
        failure: BaseException | None = None
        try:
            full_slug = ledger_append(repo, build, push=push_ledger, max_retries=max_retries)
        except BaseException as exc:
            # A push that timed out after origin took it, or an interrupt in the
            # fetch after it, still won the number: undo it like any other failure.
            won = _recorded_claim(repo, attempted)
            if won is None:
                raise
            if won is _UNKNOWN:
                number = format_number(attempted["number"])
                raise ClaimFailed(
                    f"claim of {number}-{slug} failed and the ledger could not be re-read to "
                    f"tell whether origin recorded it: {exc}. Check the ledger; if it shows "
                    f"the claim, run `ticket.py abandon {number}`"
                ) from exc
            full_slug, failure = str(won), exc
        if failure is None:
            try:
                heartbeat()
                # Create-after-push: only the winning number reaches here.
                _create_branch_and_worktree(repo, full_slug, slug, title, who, push=push_branch)
            except BaseException as exc:
                failure = exc
        if failure is not None:
            _fail_claim(repo, full_slug, slug, failure, push_ledger=push_ledger,
                        push_branch=push_branch)
        return full_slug
    finally:
        _release_claim_locks(locks)  # each release checks the lock is still ours


#: `_recorded_claim`'s answer when the ledger could not be fetched or read, so
#: it may hold the claim: `claim()` must not guess, and tells the user to check.
_UNKNOWN = object()


def _recorded_claim(repo: Path, attempted: dict) -> object:
    """The full slug of ``attempted`` if the ledger holds it, after a fresh
    fetch; None when it does not, or before any attempt; ``_UNKNOWN`` when the
    ledger cannot be fetched or read, so it may hold the claim."""
    if not attempted:
        return None
    try:
        fetched = _backend(repo).ledger_fetch(repo)
        records = ledger_read(repo)
    except (RuntimeError, OSError, subprocess.SubprocessError):
        return _UNKNOWN
    if fetched is False:
        return _UNKNOWN
    keys = ("event", "number", "slug", "owner", "ts")
    if any(all(r.get(k) == attempted[k] for k in keys) for r in records):
        return f"{format_number(attempted['number'])}-{attempted['slug']}"
    return None


def _fail_claim(
    repo: Path, full_slug: str, slug: str, failure: BaseException, *, push_ledger: bool,
    push_branch: bool,
) -> NoReturn:
    """Undo the claim, then raise: an interrupt unchanged, anything else as ClaimFailed."""
    problems, interrupt = _undo_claim(repo, full_slug, slug, failure, push_ledger=push_ledger,
                                      push_branch=push_branch)
    number = full_slug[:4]
    hint = (f" (if the ledger does not show it, run `ticket.py abandon {number}`)"
            if problems or interrupt is not None else "")
    if not isinstance(failure, Exception) or interrupt is not None:
        print(f"claim: {full_slug} was interrupted after its number was recorded; "
              f"number {number} is abandoned{hint}", file=sys.stderr)
        raise interrupt if interrupt is not None else failure
    detail = f"; the undo also failed: {'; '.join(problems)}" if problems else ""
    raise ClaimFailed(
        f"claim of {full_slug} failed after its number was recorded: {failure}{detail}. "
        f"Number {number} is abandoned{hint}"
    ) from failure


def _acquire_claim_locks(repo: Path) -> list[Path]:
    """Take every lock in :func:`_claim_locks` in order; on failure release the
    ones already taken. Returns the held locks."""
    locks: list[Path] = []
    try:
        for lock in _claim_locks(repo):
            _acquire_ticket_lock(lock)
            locks.append(lock)
    except BaseException:
        _release_claim_locks(locks)
        raise
    return locks


def _release_claim_locks(locks: list[Path]) -> None:
    """Release ``locks`` in reverse acquisition order."""
    for lock in reversed(locks):
        _release_ticket_lock(lock)


def _undo_claim(
    repo: Path, full_slug: str, slug: str, exc: BaseException, *, push_ledger: bool,
    push_branch: bool,
) -> tuple[list[str], BaseException | None]:
    """Best-effort undo of a claim whose number was recorded but whose branch,
    worktree, cache or issue could not all be made (FR-5).

    The ledger's `abandoned` event goes first: it is the durable record, and
    idempotent. Every step runs even if one is interrupted; the first interrupt
    is returned for the caller to re-raise. Returns (failed steps, interrupt)."""
    problems: list[str] = []
    interrupt: BaseException | None = None
    branch = f"ticket/{full_slug}"
    reason = f"claim failed: {_one_line(str(exc) or type(exc).__name__)}"

    def abandon() -> None:
        _append_lifecycle(repo, "abandoned", int(full_slug[:4]),
                          {"slug": slug, "reason": reason}, push=push_ledger)

    steps = (
        (f"recording number {full_slug[:4]} as abandoned", abandon),
        ("discarding the ticket's state", lambda: _backend(repo).discard_claim(repo, full_slug)),
        (f"removing {branch}", lambda: problems.extend(
            _remove_claim_branch(repo, branch, push=push_branch))),
    )
    for what, step in steps:
        try:
            step()
        except Exception as err:  # noqa: BLE001 - best effort: each failure is reported
            problems.append(f"{what}: {err}")
        except BaseException as err:  # noqa: BLE001 - kept and re-raised by the caller after the rest
            problems.append(f"{what}: interrupted")
            interrupt = interrupt or err
    return problems, interrupt


def _remove_claim_branch(repo: Path, branch: str, *, push: bool) -> list[str]:
    """Remove the claim's worktree and branch (and origin's when it was
    pushed); what is still there afterwards."""
    left: list[str] = []
    _remove_worktree_and_branch(repo, branch)
    if worktrees.find(repo, branch) is not None:
        left.append(f"the worktree of {branch} is still there")
    if git(repo, "rev-parse", "--verify", "--quiet", f"refs/heads/{branch}", check=False).returncode == 0:
        left.append(f"the local branch {branch} is still there")
    if push and gitio.has_remote(repo):
        listed = git(repo, "ls-remote", "--heads", "origin", branch, check=False,
                     timeout=gitio.FETCH_TIMEOUT_SECONDS)
        if listed.returncode == 0 and listed.stdout.strip():
            deleted = gitio.push(repo, "origin", "--delete", branch,
                                 timeout=gitio.PUSH_TIMEOUT_SECONDS)
            if deleted.returncode != 0:
                left.append(f"origin's {branch} could not be deleted: {deleted.stderr.strip()}")
    return left


def _fold_archive(repo: Path, slug: str) -> None:
    """Stage a delivered ticket's archive into the pending delivery commit."""
    _backend(repo).close_stage(repo, slug, "delivered")


def _slug_number(slug: str) -> int | None:
    """Ticket number embedded in a `XXXX-<name>` slug, or None."""
    return _ticket_number(slug)


def _append_lifecycle(
    repo: Path, event: str, number: int, extra: dict | None = None, *, push: bool = True
) -> None:
    """Append a terminal/lifecycle event (`delivered`/`cancelled`/`abandoned`/
    `reopened`) idempotently by `(event, number)`, honoring the push invariant.

    Non-claim events keep their number across retries (a rejected push is just a
    concurrent append: re-fetch and re-apply on top of the newer ledger)."""

    def build(records: list[dict]) -> tuple[list[dict], None]:
        for r in records:
            if r.get("event") == event and r.get("number") == number:
                return [], None  # already recorded — idempotent
        line = {"event": event, "number": number}
        if extra:
            line.update(extra)
        line["ts"] = gitio.now()
        return [line], None

    ledger_append(repo, build, push=push, max_retries=5)


def _branch_tip(repo: Path, branch: str) -> str:
    """The SHA `refs/heads/<branch>` names: the full ref, never the short name,
    which a same-named tag would shadow. The frozen-net check and the squash
    both use this one SHA, so a branch that moves between them cannot slip a
    changed net past the check. (The review-readiness check resolves the
    branch on its own, before this.)"""
    resolved = git(repo, "rev-parse", "--verify", "--quiet", f"refs/heads/{branch}^{{commit}}", check=False)
    if resolved.returncode != 0:
        raise RuntimeError(f"no local branch {branch!r} to deliver")
    return resolved.stdout.strip()


def _refuse_frozen_net(repo: Path, tip: str, verb: str) -> None:
    """Refuse, before anything is merged, a squash that changes a test-harness
    frozen net (ticket 0093, FR-12)."""
    from gates.frozen_net import check_delivery

    errors = check_delivery(repo, tip)
    if errors:
        codes = ", ".join(sorted({error.code or "" for error in errors}))
        details = "; ".join(error.message for error in errors)
        raise RuntimeError(f"{verb}: refusing to deliver ({codes}): {details}. Nothing was merged.")


def delivery_problems(repo: Path, branch: str, tip: str | None = None) -> list[str]:
    """Why `branch` may not be delivered yet (ticket 0099, FR-10); [] when it may.

    Delivery merges the committed tip, so the files a gate stamp vouches for must
    be exactly those: the branch's worktree must be clean (outside `.tickets/`,
    `.harness/` and `gate-findings.md`), its `HEAD` must be the tip, the tip must
    contain the commit it lands on, and its project directory must hold a
    `promote` stamp for its current files and grading configuration. Every
    check reads the worktree through the main checkout's record (ticket 0104)."""
    checkout = worktrees.find(repo, branch)
    if checkout is None:
        return [f"no worktree holds {branch!r}: delivery needs the checkout its gate ran in"]
    project_dir = checkout / worktrees.project_offset(repo)
    main_project = worktrees.main_project_dir(repo)
    call = f'gate_run_on_dir("{project_dir}", "auto", "{main_project}")'
    problems: list[str] = []
    try:
        # Ticket 0104 (FR-6): the checkout's HEAD, its status, the digest and the
        # stamp location all come from the main checkout's record of the
        # worktree, never from the checkout's own `.git` file.
        trust = trusted_root.resolve(trusted_root.anchor(main_project), project_dir)
        head = trust.checkout.head if trust.checkout is not None else None
        with gate_stamp.pinned_for(trust):
            dirty = gate_stamp.uncommitted(checkout)
            if dirty:
                problems.append(f"{checkout} has uncommitted changes: {', '.join(dirty)}")
            tip = tip or _branch_tip(repo, branch)
            if head != tip:
                problems.append(f"{checkout} is at {head}, not the delivered tip {tip} of {branch!r}")
            # The squash lands on this checkout's HEAD: unless the tip already holds
            # it, the delivered tree is one the gate never graded (main moved on).
            target = git(repo, "rev-parse", "HEAD").stdout.strip()
            if git(repo, "merge-base", "--is-ancestor", target, tip, check=False).returncode != 0:
                problems.append(
                    f"{branch!r} does not contain {target}, the commit it would be delivered "
                    "onto; rebase it, then gate it again")
            verdict = gate_stamp.check(project_dir, trust.t, branch=trust.branch)
    except (gate_stamp.StampError, trusted_root.TrustError, RuntimeError) as exc:
        return problems + [str(exc)]
    if not verdict.ok:
        problems.append(
            f"{project_dir} has no passing gate stamp ({verdict.reason}); run {call}")
    return problems


def _refuse_ungated(repo: Path, branch: str, tip: str, verb: str) -> None:
    """Refuse, before anything is merged, a branch without a passing gate stamp."""
    problems = delivery_problems(repo, branch, tip)
    if problems:
        raise RuntimeError(f"{verb}: refusing to deliver: {'; '.join(problems)}. Nothing was merged.")


def deliver_commit(repo: Path, branch: str, slug: str, title: str) -> dict[str, str]:
    """Squash-merge `branch`, fold the `→ done` transition + `completed/` archive
    into that one commit. Leaves the branch and worktree untouched — this is the
    gate half of delivery: `deliver_publish()` must run next to push, record the
    ledger event, and clean up.

    Under the `.harness-tickets` model this is the *first* time `main` sees the
    ticket. Mirrors the archive pattern (OS mv + `git rm --cached` + `git add`) —
    never `git mv`, which is unsound against the index `merge --squash` leaves."""
    if branch == TICKETS_BRANCH:
        raise RuntimeError(
            "deliver_commit: refusing to merge .harness-tickets into main "
            "(the coordination branch is never merged)."
        )
    # A refused write (migration marker, stale epoch) or unreviewed content must
    # stop before anything is staged.
    _backend(repo).check_writable(repo)
    review_loop.require_ready(repo, "code", slug, branch)
    tip = _branch_tip(repo, branch)
    _refuse_frozen_net(repo, tip, "deliver_commit")
    _refuse_ungated(repo, branch, tip, "deliver_commit")
    # 0. Record the pre-merge SHA (used by a post-merge smoke-test revert report;
    #    distinct from the merge-commit SHA captured below).
    pre_merge_sha = git(repo, "rev-parse", "HEAD").stdout.strip()

    # 1. Stage the whole branch diff (code + branch's ticket directory) — no commit,
    #    and no merge commit, so commits-since-claim stays at one.
    git(repo, "merge", "--squash", tip)

    # 2-4. Fold the → done transition + the archive into the pending commit.
    _fold_archive(repo, slug)

    # 5. One commit: full code diff + completed/<slug>/ at done, no active ticket directory.
    subject = f"feat: {slug} {title} (squash)"
    gitio.commit(repo, subject)
    merge_commit_sha = git(repo, "rev-parse", "HEAD").stdout.strip()

    return {
        "pre_merge_sha": pre_merge_sha,
        "merge_commit_sha": merge_commit_sha,
        "subject": subject,
    }


def _remove_worktree_and_branch(repo: Path, branch: str) -> None:
    """Local cleanup shared by `_cleanup_delivered()` and the cancel/abandon
    helper: force-remove the worktree, then force-delete the branch. `-D` (not `-d`)
    because a squash leaves the branch without merge ancestry, so git never
    considers it "fully merged". A missing worktree is pruned, never an error."""
    path = worktrees.find(repo, branch)
    if path is None:
        git(repo, "worktree", "prune", check=False)
    else:
        git(repo, "worktree", "remove", "--force", str(path), check=False)
    git(repo, "branch", "-D", branch, check=False)


def _one_line(text: str) -> str:
    """git's multi-line stderr folded into one line, so a warning stays one line."""
    return " ".join(text.split())


#: The manual follow-up every kept-branch warning ends with.
_MANUAL_REMOTE_DELETE = "remove it by hand with `git push origin --delete {}` once checked"


def _delete_delivered_remote(repo: Path, branch: str, local_tip: str | None) -> str | None:
    """Delete `origin/<branch>` if origin holds no commits outside `local_tip`.

    Returns a warning for every outcome that leaves a branch behind on origin,
    `None` when it was deleted or there was nothing to delete. Never raises:
    by the time delivery cleans up, `main` is already published. The delete is
    leased to the SHA the containment check inspected, so a branch that moves
    in between is kept rather than lost."""
    if not gitio.has_remote(repo):
        return None
    ref = f"refs/heads/{branch}"
    manual = _MANUAL_REMOTE_DELETE.format(branch)
    listed = git(repo, "ls-remote", "origin", ref, check=False)
    if listed.returncode != 0:
        return (
            f"could not read origin/{branch} ({_one_line(listed.stderr)}); left it in place "
            f"(local {local_tip or 'none'}); {manual}"
        )
    remote = None
    for line in listed.stdout.splitlines():
        sha, _, name = line.partition("\t")
        if name == ref:
            remote = sha.strip()
    if remote is None:
        return None
    if local_tip is None:
        return f"kept origin/{branch} at {remote}: no local branch to compare it with; {manual}"
    known = git(repo, "cat-file", "-e", f"{remote}^{{commit}}", check=False).returncode == 0
    contained = known and git(
        repo, "merge-base", "--is-ancestor", remote, local_tip, check=False
    ).returncode == 0
    if not contained:
        return (
            f"kept origin/{branch}: its tip {remote} has commits outside the delivered "
            f"{local_tip}; {manual}"
        )
    lease = f"--force-with-lease={ref}:{remote}"
    try:
        pushed = gitio.push(repo, "origin", lease, "--delete", branch)
    except gitio.PushVetoed as exc:
        return f"kept origin/{branch} at {remote} (local {local_tip}): {exc}; {manual}"
    if pushed.returncode != 0:
        return (
            f"kept origin/{branch} at {remote} (local {local_tip}): "
            f"{_one_line(pushed.stderr)}; {manual}"
        )
    return None


def _cleanup_delivered(repo: Path, branch: str) -> None:
    """Delivery's cleanup tail: the local worktree and branch, then the branch on
    origin when that is provably safe (`_delete_delivered_remote`). Cancel and
    abandon use `_remove_branch_and_worktree`, whose remote delete is
    unconditional: they discard by intent, delivery only what `main` now holds."""
    # The full ref, never the short name: git resolves a same-named tag first.
    resolved = git(repo, "rev-parse", "--verify", "--quiet", f"refs/heads/{branch}", check=False)
    local_tip = resolved.stdout.strip() if resolved.returncode == 0 else None
    _remove_worktree_and_branch(repo, branch)
    problem = _delete_delivered_remote(repo, branch, local_tip)
    if problem:
        print(f"warning: {problem}", file=sys.stderr)


def deliver_publish(repo: Path, slug: str, branch: str) -> None:
    """Push HEAD's branch; only on a successful push record the ledger `delivered`
    event and remove the ticket's worktree and branch. On a rejected push (e.g.
    another developer advanced main between the squash and the push), raise and
    leave both intact so the lead can rebase and retry — the squashed commit made
    by `deliver_commit()` is never the only copy of the branch's source history
    while it is discarded."""
    # The smoke test sits between commit and publish: a marker or epoch set
    # meanwhile must stop the push, not just the ledger record after it.
    _backend(repo).check_writable(repo)
    # Read before the push: once delivered, the ledger no longer lists the
    # adopted branches as the ticket's (ticket 0108).
    branches = _branches_to_clear(repo, slug, branch)
    if not gitio.push_current_branch(repo):
        raise RuntimeError(
            f"deliver_publish: pushing the squashed commit to origin was rejected — "
            f"leaving the worktree and branch {branch!r} intact. Rebase onto the "
            f"updated main and retry the delivery."
        )
    # Record delivery in the ledger (idempotent; main is already correct, so a
    # ledger race never blocks delivery — the append simply retries).
    number = _slug_number(slug)
    if number is not None:
        sha = git(repo, "rev-parse", "HEAD").stdout.strip()
        _append_lifecycle(repo, "delivered", number, {"sha": sha})
    _backend(repo).close_finalize(repo, slug, "delivered")
    _cleanup_delivered(repo, branch)
    _clear_retired(repo, slug, branches)


def _branches_to_clear(repo: Path, slug: str, branch: str) -> list[str]:
    """``branch`` and every branch the ledger adopted for ``slug``'s ticket,
    whose retirements go with the ticket. A ledger error leaves ``[branch]``,
    with a warning: the delivery itself must not fail on it."""
    number = _slug_number(slug)
    if number is None:
        return [branch]
    try:
        found = ledger_events.ticket_branches(ledger_read(repo), number)
    except StorageError as exc:
        print(f"ticket: cannot read the ledger for {slug}'s adopted branches: {exc}; "
              f"clearing only {branch}'s retired tests", file=sys.stderr)
        return [branch]
    return list(dict.fromkeys([branch, *found]))


def deliver_squash(repo: Path, branch: str, slug: str, title: str) -> str:
    """Deliver a ticket branch as a single squashed commit on the current branch.

    Composes `deliver_commit()` (squash + fold archive + commit) and
    `deliver_publish()` (push + ledger record + cleanup) — kept as one call for
    callers that don't need to gate between the two (e.g. a smoke test)."""
    result = deliver_commit(repo, branch, slug, title)
    deliver_publish(repo, slug, branch)
    return result["subject"]


def _check_batch(
    repo: Path, batch_branch: str, members: list[dict[str, str]], tip: str
) -> list[str]:
    """Refuse, before anything changes, unless the batch is `ready`, its member
    heads chain along the batch branch to its tip, and the members are the
    reviewed ones. `tip` is the batch branch's SHA, resolved once by the caller.
    Returns the members' ticket directories from the git top level.

    Only commits inside those directories may follow the last head: the batch
    review record, statuses, and critique pointers."""
    if not members:
        raise RuntimeError("deliver_squash_batch: no members")
    slugs = [member["slug"] for member in members]
    review_loop.require_ready(repo, "batch", slugs[0], batch_branch, members=slugs)
    offset = worktrees.project_offset(repo)
    ticket_dirs = [(offset / layout.TICKETS_DIR / slug).as_posix() for slug in slugs]
    chain = [member["head"] for member in members] + [tip]
    for older, newer in zip(chain, chain[1:]):
        found = git(repo, "merge-base", "--is-ancestor", older, newer, check=False)
        if found.returncode != 0:
            raise RuntimeError(
                f"deliver_squash_batch: member heads do not form a chain on {batch_branch!r}: "
                f"{older} is not an ancestor of {newer}"
            )
    later = git(repo, "diff", "--name-only", "--no-renames", chain[-2], tip).stdout.splitlines()
    ticket_prefixes = tuple(f"{path}/" for path in ticket_dirs)
    if any(not name.startswith(ticket_prefixes) for name in later):
        raise RuntimeError(
            f"deliver_squash_batch: the last member's head is stale: {batch_branch!r} "
            "has later commits"
        )
    return ticket_dirs


def _range_commit(top: Path, base: str, head: str, excluded: list[str]) -> str:
    """A commit on `base` holding `head`'s tree, with `excluded` left as in `base`.
    `top` is the git top level, which the `excluded` paths are relative to."""
    with tempfile.TemporaryDirectory() as scratch:
        env = {"GIT_INDEX_FILE": str(Path(scratch) / "index")}
        git(top, "read-tree", head, env=env)
        for path in excluded:
            git(top, "rm", "-r", "-f", "-q", "--cached", "--ignore-unmatch", "--", path, env=env)
            if git(top, "ls-tree", base, "--", path).stdout.strip():
                git(top, "read-tree", f"--prefix={path}/", f"{base}:{path}", env=env)
        tree = git(top, "write-tree", env=env).stdout.strip()
    return git(
        top, "-c", "commit.gpgsign=false", "commit-tree", tree, "-p", base, "-m", "batch range"
    ).stdout.strip()


def deliver_squash_batch(
    repo: Path, batch_branch: str, members: list[dict[str, str]]
) -> list[str]:
    """Deliver a batch integration branch as one squashed commit *per member*.

    `members` is an ordered list of `{"slug", "title", "head"}`, where `head` is
    the boundary rev on `batch_branch` that ends that member's commit range. The
    last member's `head` should be batch HEAD so combined-critic repairs (made
    after the last member's build) fold into that member's commit.

    Each member's cumulative delta is cherry-picked (`-n`, so its per-source
    commits collapse to one) onto the current branch and committed as a single
    `feat: <slug> <title> (squash)` commit that also folds that member's
    `completed/<slug>/` archive at `done`. The commits publish in ONE push — so a
    batch is atomic on `main` — and only on a successful publish are the batch
    branch and every member's vestigial per-ticket branch/worktree removed. A
    cherry-pick conflict or a rejected push raises with everything intact
    (fail-closed), mirroring `deliver_squash`.

    Before any cherry-pick is attempted, every member's branch head is probed
    (read-only) for a `refine-touched.md` marker in its ticket
    directory. A marker means that member's design scope was machine-adjusted by
    a `/refine` pass and must never merge unseen into an atomic batch — a marked
    member at any position raises RuntimeError before the first cherry-pick, so
    no commit or index state is touched."""
    backend = _backend(repo)
    backend.check_writable(repo)
    # One SHA for the batch tip: the marker probe, the checks, the frozen-net
    # refusal and the ticket-directory reads all see the same commit. A missing
    # branch still reaches the marker probe (which then reads nothing there)
    # and is refused just after it.
    try:
        tip = _branch_tip(repo, batch_branch)
    except RuntimeError:
        tip = None
    marked = [
        member["slug"]
        for member in members
        if any(
            backend.read_at(repo, rev, member["slug"], layout.REFINE_MARKER) is not None
            for rev in (member["head"], tip or f"refs/heads/{batch_branch}")
        )
    ]
    if marked:
        raise RuntimeError(
            f"deliver_squash_batch: member(s) {', '.join(marked)} carry a "
            "refine-touched.md marker (a /refine pass revised their design scope) "
            "and must not merge unseen into an atomic batch — deliver them "
            "individually via `/autopilot <slug>` after review. No cherry-pick "
            "was attempted; the batch branch and all member branches are intact."
        )

    tip = tip or _branch_tip(repo, batch_branch)
    ticket_dirs = _check_batch(repo, batch_branch, members, tip)
    _refuse_frozen_net(repo, tip, "deliver_squash_batch")
    _refuse_ungated(repo, batch_branch, tip, "deliver_squash_batch")
    top = Path(git(repo, "rev-parse", "--show-toplevel").stdout.strip())

    subjects: list[str] = []
    prev = git(repo, "merge-base", "HEAD", members[0]["head"]).stdout.strip()
    for member, ticket_dir in zip(members, ticket_dirs):
        slug, title, head = member["slug"], member["title"], member["head"]
        # Squash this member's range onto the delivery line: one synthetic commit
        # holding the range's code delta. Ticket directories are left out: their
        # files are taken once, from the batch tip, so a late write to an earlier
        # member's directory cannot conflict with its archive.
        squashed = _range_commit(top, prev, head, ticket_dirs)
        picked = git(repo, "cherry-pick", "--no-commit", squashed, check=False)
        if picked.returncode != 0:
            git(repo, "cherry-pick", "--abort", check=False)
            raise RuntimeError(
                f"deliver_squash_batch: cherry-pick of member {slug!r} range "
                f"{prev}..{head} conflicted: {picked.stderr.strip()} — batch branch "
                f"{batch_branch!r} and all member branches left intact."
            )
        if git(top, "ls-tree", tip, "--", ticket_dir).stdout.strip():
            git(top, "checkout", tip, "--", ticket_dir)
        _fold_archive(repo, slug)
        subject = f"feat: {slug} {title} (squash)"
        gitio.commit(repo, subject)
        subjects.append(subject)
        prev = head

    # Publish all N commits atomically. Only on a successful publish do we destroy
    # the source history — otherwise the squashed commits would survive only locally
    # while their branches are deleted. On a rejected push, stop with everything
    # intact so the lead can rebase and retry.
    retiring = [batch_branch, *(b for member in members for b in
                                _branches_to_clear(repo, member["slug"], f"ticket/{member['slug']}"))]
    if not gitio.push_current_branch(repo):
        raise RuntimeError(
            f"deliver_squash_batch: pushing the {len(subjects)} squashed commit(s) to "
            f"origin was rejected — leaving the batch branch {batch_branch!r} and every "
            f"member branch intact. Rebase onto the updated main and retry the delivery."
        )

    # Record one `delivered` ledger event per member (idempotent; the batch is
    # already atomic on `main`, so a ledger race never blocks delivery).
    head_sha = git(repo, "rev-parse", "HEAD").stdout.strip()
    for member in members:
        number = _slug_number(member["slug"])
        if number is not None:
            _append_lifecycle(repo, "delivered", number, {"sha": head_sha})
        backend.close_finalize(repo, member["slug"], "delivered")

    _cleanup_delivered(repo, batch_branch)
    for member in members:
        _cleanup_delivered(repo, f"ticket/{member['slug']}")
    _clear_retired(repo, members[0]["slug"], retiring)
    return subjects


# ── terminal lifecycle (main-free): cancel / abandon / reopen ──────────────

def _resolve_claim(repo: Path, ident: str) -> dict:
    """The most recent `claim` record matching `ident` (a bare number, a 4-digit
    id, or a full `XXXX-slug`)."""
    key = ident.strip()
    match: dict | None = None
    for r in ledger_read(repo):
        if r.get("event") != "claim":
            continue
        number = r.get("number")
        slug = r.get("slug", "")
        full = f"{format_number(number)}-{slug}" if isinstance(number, int) else ""
        if key in (str(number), format_number(number) if isinstance(number, int) else "", slug, full):
            match = r
    if match is None:
        raise FileNotFoundError(f"no claim in the ledger for {ident!r}")
    return match


def _full_slug_of(record: dict) -> str:
    return f"{format_number(record['number'])}-{record['slug']}"


def _branch_of(record: dict, full_slug: str) -> str:
    """The record's ledger branch, or the conventional `ticket/<full_slug>` when
    an older/migrated claim record lacks the field."""
    return record.get("branch") or f"ticket/{full_slug}"


def _title_of(record: dict, full_slug: str) -> str:
    """The record's title, or `full_slug` itself when an older/migrated claim
    record lacks the field."""
    return record.get("title", full_slug)


def _read_ticket_docs(repo: Path, full_slug: str, branch: str) -> dict[str, str]:
    return _backend(repo).documents(repo, full_slug, branch)


def _remove_branch_and_worktree(repo: Path, branch: str, *, push: bool) -> None:
    _remove_worktree_and_branch(repo, branch)
    if push and gitio.has_remote(repo):
        gitio.push(repo, "origin", "--delete", branch)


def _terminate(repo: Path, ident: str, event: str, *, push: bool = True) -> int:
    """Shared body for `cancel`/`abandon`: append the terminal ledger event AND
    archive the ticket docs onto `.harness-tickets` (under `<event>/<slug>/`) in
    one transaction, then remove the branch + worktree. **No `main` commit.**"""
    ensure_tickets_branch(repo, push=push)
    _backend(repo).check_writable(repo)
    record = _resolve_claim(repo, ident)
    number = record["number"]
    full_slug = _full_slug_of(record)
    branch = _branch_of(record, full_slug)
    preferred = ledger_events.ticket_branches(ledger_read(repo), number) or [branch]
    branches = list(dict.fromkeys([branch, *preferred]))
    # The documents come from the ticket's checkout: its preferred branch whose
    # worktree holds the status (ticket 0108), else the claim branch.
    docs = _read_ticket_docs(repo, full_slug, _checkout_branch(repo, full_slug, preferred) or branch)
    outcome = "cancelled" if event == "cancelled" else "abandoned"
    backend = _backend(repo)
    backend.close_stage(repo, full_slug, outcome)
    line = {"event": event, "number": number, "slug": record["slug"], "ts": gitio.now()}
    backend.ledger_close(repo, line, docs, push=push)
    backend.close_finalize(repo, full_slug, outcome)
    _remove_branch_and_worktree(repo, branch, push=push)
    _clear_retired(repo, full_slug, branches)
    return number


def _checkout_branch(repo: Path, full_slug: str, branches: list[str]) -> str | None:
    """The first of ``branches`` (in preference order) whose worktree holds
    ``full_slug``'s status; None when none does."""
    backend = _backend(repo)
    for candidate in branches:
        worktree = worktrees.find(repo, candidate)
        if worktree is None:
            continue
        for directory in (backend.status_dir(repo, worktree, full_slug),
                          _join_ticket_dir(worktree, Path("."), full_slug)):
            if (directory / "status.md").is_file():
                return candidate
    return None


# ── retired tests (ticket 0105) ─────────────────────────────────────────────

def _retired_root(repo: Path) -> Path:
    """T: the main checkout's project directory, where the retired-tests file lives."""
    return worktrees.main_project_dir(repo)


def _clear_retired(repo: Path, ident: str, branches: list[str]) -> None:
    """Remove ``branches``' retirements after a delivery or close. The ticket is
    already closed by then, so a failure is reported, never raised."""
    try:
        t = _retired_root(repo)
        for branch in dict.fromkeys(branches):
            if retired_tests.clear(t, branch):
                audit.record("retire-tests", ident, f"cleared {branch}", root=t)
    except (retired_tests.RetiredTestsError, worktrees.WorktreeError, OSError) as exc:
        print(f"ticket: could not clear the retired tests of {', '.join(branches)}: {exc}; "
              f"run `ticket.py retire-tests {ident} --clear`", file=sys.stderr)


def _baseline_ids(t: Path, branch: str) -> dict[str, set[str]]:
    """The ids the merge-base baseline cache records for ``branch``'s checkout."""
    from gates import _baseline  # deferred: the gates package is heavy

    anchor = trusted_root.anchor(t)
    checkout = next((c for c in trusted_root.checkouts(anchor) if c.branch == branch), None)
    if checkout is None or not checkout.record:
        raise retired_tests.RetiredTestsError(f"no checkout of {branch!r} is listed; run the gate first")
    offset = worktrees.project_offset(t)
    trust = trusted_root.resolve(anchor, checkout.path / offset)
    sha = trusted_root.base_commit(trust)
    found = (_baseline.cached_present(trust.common_dir, checkout.record, sha)
             if sha and trust.common_dir is not None else {})
    if not found:
        raise retired_tests.RetiredTestsError(
            f"no merge-base baseline is cached for {branch!r}; run the gate on it first")
    return found


def retire_tests(repo: Path, ident: str, patterns: list[str], reason: str,
                 branch: str | None = None) -> list[retired_tests.Entry]:
    """Retire the concrete ids ``patterns`` name in ``branch``'s baseline
    (default: the ticket's branch), for the lead (FR-1)."""
    record = _resolve_claim(repo, ident)
    full_slug = _full_slug_of(record)
    branch = branch or _branch_of(record, full_slug)
    reason = retired_tests.check_reason(reason)
    t = _retired_root(repo)
    ids = retired_tests.expand_cached(patterns, _baseline_ids(t, branch))
    retired_tests.ensure_ignored(t)
    added = retired_tests.add(t, branch, ids, reason, owner(repo))
    audit.record("retire-tests", full_slug,
                 f"retired {len(added)} test(s) on {branch}: {reason}", root=t)
    return added


def _retire_cli(repo: Path, args: list[str]) -> int:
    usage = ("usage: ticket retire-tests <id> [--branch <name>] "
             "(--reason <text> <test>... | --list | --clear)")
    values: dict[str, str] = {}
    flags: set[str] = set()
    positional: list[str] = []
    rest = list(args)
    while rest:
        arg = rest.pop(0)
        if arg in ("--reason", "--branch"):
            if not rest or arg in values:
                print(usage, file=sys.stderr)
                return 2
            values[arg] = rest.pop(0)
        elif arg in ("--list", "--clear"):
            flags.add(arg)
        elif arg.startswith("--"):
            print(usage, file=sys.stderr)
            return 2
        else:
            positional.append(arg)
    if not positional:
        print(usage, file=sys.stderr)
        return 2
    ident, tests = positional[0], positional[1:]
    reason = values.get("--reason")
    if flags and (tests or reason is not None or len(flags) > 1):
        print(usage, file=sys.stderr)
        return 2
    if not flags and (not tests or reason is None or not reason.strip()):
        print(usage, file=sys.stderr)
        return 2
    try:
        record = _resolve_claim(repo, ident)
        full_slug = _full_slug_of(record)
        branch = values.get("--branch") or _branch_of(record, full_slug)
        t = _retired_root(repo)
        if "--list" in flags:
            for test, why in sorted(retired_tests.for_branch(retired_tests.load(t), branch).items()):
                print(f"{test}\t{why}")
            return 0
        if "--clear" in flags:
            cleared = retired_tests.clear(t, branch)
            audit.record("retire-tests", full_slug, f"cleared {branch} ({cleared})", root=t)
            print(f"cleared {cleared} retired test(s) on {branch}")
            return 0
        added = retire_tests(repo, ident, tests, reason or "", branch)
    except (retired_tests.RetiredTestsError, trusted_root.TrustError, worktrees.WorktreeError,
            FileNotFoundError) as exc:
        print(f"retire-tests: {exc}", file=sys.stderr)
        return 1
    for entry in added:
        print(f"retired {entry.test} on {entry.branch}")
    print("re-run the gate so the stamp covers the retirements")
    return 0


def cancel(repo: Path, ident: str, *, push: bool = True) -> int:
    """Cancel an in-flight ticket: `cancelled` ledger event + docs archived onto
    `.harness-tickets`; branch/worktree removed. Never touches `main`."""
    return _terminate(repo, ident, "cancelled", push=push)


def abandon(repo: Path, ident: str, *, push: bool = True) -> int:
    """Abandon an in-flight ticket (identical to cancel, distinct event)."""
    return _terminate(repo, ident, "abandoned", push=push)


def _local_branch_exists(repo: Path, branch: str) -> bool:
    ref = f"refs/heads/{branch}"
    return git(repo, "rev-parse", "--verify", "--quiet", ref, check=False).returncode == 0


def reopen(repo: Path, ident: str, *, push: bool = True) -> str:
    """Reopen a terminal ticket onto a fresh branch off `main` HEAD.

    Raises when the local branch still exists: its contents would silently
    replace "fresh off main". A delivered ticket's stale remote branch is
    replaced only under `--force-with-lease`. The backend restores the archived
    documents at `status: solution`; a `reopened` ledger event follows."""
    worktrees.relative_root(repo)  # a bad worktree setting fails before any ledger write
    ensure_tickets_branch(repo, push=push)
    _backend(repo).check_writable(repo)  # refuse before anything else is looked at
    record = _resolve_claim(repo, ident)
    number = record["number"]
    full_slug = _full_slug_of(record)
    branch = f"ticket/{full_slug}"
    if _local_branch_exists(repo, branch):
        raise RuntimeError(
            f"reopen: local branch {branch!r} already exists — delete or rename it first"
        )
    who = record.get("owner", owner(repo))
    title = _title_of(record, full_slug)
    backend = _backend(repo)
    _docs, delivered = backend.archived_documents(repo, full_slug)
    stub = _stub_text(full_slug[:4], record["slug"], title, who)
    backend.reopen(repo, full_slug, stub, delivered=delivered, push=push)
    _append_lifecycle(repo, "reopened", number, {"slug": record["slug"]}, push=push)
    return full_slug


# ── migration: seed the ledger from the pre-existing ticket directories ────────

def migrate(repo: Path, *, push: bool = True) -> int:
    """One-shot: seed `ledger.jsonl` from the existing in-flight
    and completed (terminal) ticket directories. Emits a `claim` per ticket and a
    `delivered`/`cancelled`/`abandoned` for terminal ones. Idempotent — a number
    already claimed in the ledger is skipped, so re-running never duplicates.
    Returns the count of events appended. Existing `main` claim stubs are left as
    history; the helper simply stops writing new ones."""
    ensure_tickets_branch(repo, push=push)
    who = owner(repo)
    scanned = _scan_for_migration(repo, who)

    def build(records: list[dict]) -> tuple[list[dict], int]:
        have_claim = {r["number"] for r in records if r.get("event") == "claim"}
        have_terminal = {
            (r.get("event"), r.get("number"))
            for r in records
            if r.get("event") in ("delivered", "cancelled", "abandoned")
        }
        events: list[dict] = []
        for entry in scanned:
            number = entry["number"]
            if number not in have_claim:
                events.append(
                    {
                        "event": "claim",
                        "number": number,
                        "slug": entry["slug"],
                        "title": entry["title"],
                        "owner": entry["owner"],
                        "branch": f"ticket/{number:04d}-{entry['slug']}",
                        "ts": gitio.now(),
                    }
                )
            terminal = entry.get("terminal")
            if terminal and (terminal, number) not in have_terminal:
                events.append({"event": terminal, "number": number, "ts": gitio.now()})
        return events, len(events)

    return ledger_append(repo, build, push=push)


def list_tickets(repo: Path) -> list[dict]:
    """Enumerate tickets for cross-cutting queries (`/sprint`, `/stale`,
    `/ticket-status`) from the ledger — NOT a directory scan on `main`, which
    no longer holds in-flight tickets.

    In-flight = a `claim` with no terminal (`delivered`/`cancelled`/`abandoned`)
    event; fine status/effort/depends-on are joined from the local worktree's
    `status.md` when present (else the coarse `claimed`). Delivered tickets are
    read from `main`'s `completed/<slug>/`. Each record:
    `{number, slug, title, status, owner, effort, depends_on, branch, completed}`."""
    records = ledger_read(repo)
    claims: dict[int, dict] = {}
    terminal: dict[int, str] = {}
    for r in records:
        ev, num = r.get("event"), r.get("number")
        if not isinstance(num, int):
            continue
        if ev == "claim":
            claims[num] = r
        elif ev in ("delivered", "cancelled", "abandoned"):
            terminal[num] = ev
        elif ev == "reopened":
            terminal.pop(num, None)  # reopened → back in flight

    # Hoisted once (NFR-2) — never re-derived per ticket in the loop below.
    offset = _project_offset(repo)
    entries = worktrees.branch_map(repo)
    project = (entries[0].path / offset).resolve()

    backend = _backend(repo)
    preferences = ledger_events.branches_by_number(records)  # one ledger pass (NFR-2)
    out: list[dict] = []
    for num in sorted(claims):
        claim_rec = claims[num]
        slug = claim_rec.get("slug", "")
        full = f"{format_number(num)}-{slug}"
        term = terminal.get(num)
        if term == "delivered":
            continue  # surfaced from completed/ below, with its final docs
        own = ledger_events.claim_branch(claim_rec)
        # An open ticket is read from its first branch, latest adoption first,
        # whose worktree holds its status (ticket 0108); a closed one from its
        # claim branch only, so a leftover adopted worktree cannot override it.
        branches = preferences.get(num, [own]) if term is None else [own]
        fields: dict[str, str] = {}
        for candidate in branches or [own]:
            worktree = worktrees.find(repo, candidate, entries, project)
            if worktree is None:
                continue
            # Where the backend keeps it, else the flat one older checkouts used.
            for directory in (
                backend.status_dir(repo, worktree, full),
                _join_ticket_dir(worktree, Path("."), full),
            ):
                text = _read_status(directory)
                if text is not None:
                    fields = layout.parse_fields(text)
                    break
            if fields:
                break
        out.append(
            {
                "number": format_number(num),
                "slug": slug,
                "title": fields.get("title", claim_rec.get("title", full)),
                "status": fields.get("status", term or "claimed"),
                "owner": fields.get("owner", claim_rec.get("owner", "")),
                "effort": fields.get("effort"),
                "depends_on": fields.get("depends-on", fields.get("depends_on", "")),
                "branch": own,
                "branches": branches or [own],
                "completed": term in ("cancelled", "abandoned"),
                "updated": fields.get("updated", ""),
            }
        )

    for ref in _backend(repo).list_refs(repo):
        n = _ticket_number(ref.slug)
        if not ref.completed or n is None:
            continue
        text = _read_status(ref.path)
        fields = {} if text is None else layout.parse_fields(text)
        out.append(
            {
                "number": format_number(n),
                "slug": ref.slug[5:] if len(ref.slug) > 5 else ref.slug,
                "title": fields.get("title", ref.slug),
                "status": fields.get("status", "done"),
                "owner": fields.get("owner", ""),
                "effort": fields.get("effort"),
                "depends_on": fields.get("depends-on", fields.get("depends_on", "")),
                "branch": fields.get("branch", f"ticket/{ref.slug}"),
                "branches": [fields.get("branch", f"ticket/{ref.slug}")],
                "updated": fields.get("updated", ""),
                "completed": True,
            }
        )
    return out


def _read_status(ticket_dir: Path) -> str | None:
    """A report reader's tolerance: an unreadable `status.md` reads as absent."""
    try:
        return (ticket_dir / "status.md").read_text(encoding="utf-8")
    except FileNotFoundError:
        return None
    except (OSError, UnicodeDecodeError) as exc:
        print(f"ticket: skipping unreadable {ticket_dir / 'status.md'}: {exc}", file=sys.stderr)
        return None


_STATUS_TO_TERMINAL = {"done": "delivered", "cancelled": "cancelled", "abandoned": "abandoned"}


def _scan_for_migration(repo: Path, default_owner: str) -> list[dict]:
    """The repo's ticket directories as migration entries, sorted by number.
    Completed tickets carry a `terminal` event derived from status."""
    entries: dict[int, dict] = {}
    for ref in _backend(repo).list_refs(repo):
        number = _ticket_number(ref.slug)
        if number is None:
            continue
        slug = ref.slug[5:] if len(ref.slug) > 5 else ref.slug
        status_md = ref.path / "status.md"
        fields = parse_status(status_md) if status_md.exists() else {}
        entries[number] = {
            "number": number,
            "slug": fields.get("branch", "").replace(f"ticket/{number:04d}-", "") or slug,
            "title": fields.get("title", slug),
            "owner": fields.get("owner", default_owner),
            "terminal": _STATUS_TO_TERMINAL.get(fields.get("status", "")) if ref.completed else None,
        }
    return [entries[n] for n in sorted(entries)]


def _worktree_branch(arg: str) -> str:
    return arg if "/" in arg else f"ticket/{arg}"


def _worktree_cli(repo: Path, argv: list[str]) -> int:
    """`worktree path|project-dir|create|root|persist` — the only way documents
    learn where a worktree is. A miss exits `worktrees.EXIT_MISS`."""
    usage = (
        "usage: ticket worktree <path|project-dir> <slug|branch> | "
        "create <slug|branch> [--base REV] [--resume] | root [--no-local] | persist <dir>"
    )
    sub, rest = (argv[0], argv[1:]) if argv else ("", [])
    base = "HEAD"
    if "--base" in rest:
        at = rest.index("--base")
        if at + 1 >= len(rest):
            print(usage, file=sys.stderr)
            return 2
        base, rest = rest[at + 1], rest[:at] + rest[at + 2:]
    positional = [a for a in rest if not a.startswith("--")]
    needs_argument = sub in ("path", "project-dir", "create", "persist")
    if sub not in ("path", "project-dir", "create", "persist", "root") or (
        needs_argument and not positional
    ):
        print(usage, file=sys.stderr)
        return 2
    try:
        if sub == "root":
            print(worktrees.relative_root(repo, use_local="--no-local" not in rest))
        elif sub == "persist":
            project = worktrees.main_project_dir(repo)
            value = worktrees.validate_root(project, positional[0])
            changed = settings.write_worktree_dir(project, value)
            print(f"{'wrote' if changed else 'unchanged'}: worktrees.dir = {value}")
        elif sub == "create":
            branch = _worktree_branch(positional[0])
            print(worktrees.create(repo, branch, base, resume="--resume" in rest))
        else:
            lookup = worktrees.find if sub == "path" else worktrees.project_dir
            found = lookup(repo, _worktree_branch(positional[0]))
            if found is None:
                print(f"worktree: none for {positional[0]!r}", file=sys.stderr)
                return worktrees.EXIT_MISS
            print(found)
    except (worktrees.WorktreeError, settings.SettingsError) as exc:
        print(f"worktree: {exc}", file=sys.stderr)
        return 1
    return 0


def _main(argv: list[str]) -> int:
    try:
        return _run(argv)
    except storage.StorageError as exc:
        print(f"ticket: {exc}", file=sys.stderr)
        return 1


def _run(argv: list[str]) -> int:
    if not argv:
        print(
            "usage: ticket <claim|set-status|owner|cancel|abandon|reopen|deliver|"
            "deliver-commit|deliver-publish|deliver-batch|ensure-branch|migrate|"
            "next-number|list-json|worktree|retire-tests|"
            + "|".join(ticket_cli.VERBS) + "> ...",
            file=sys.stderr,
        )
        return 2
    cmd = argv[0]
    try:
        repo = find_tickets_root(Path.cwd()).parent
    except FileNotFoundError:
        if cmd != "title-at":  # reads a revision; the checkout may predate tickets
            raise
        repo = Path.cwd()
    if cmd == "worktree":
        return _worktree_cli(repo, argv[1:])
    if cmd == "retire-tests":
        return _retire_cli(repo, argv[1:])
    if cmd in ticket_cli.VERBS:
        return ticket_cli.run(cmd, repo, argv[1:])
    if cmd == "owner":
        print(owner(repo))
        return 0
    if cmd == "set-status":
        push = "--push" in argv
        positional = [a for a in argv[1:] if not a.startswith("--")]
        print(set_status(repo, positional[0], positional[1], push=push))
        return 0
    if cmd == "claim":
        flags = {a for a in argv[1:] if a.startswith("--")}
        known = {"--push", "--push-ledger", "--no-push-ledger", "--push-branch", "--no-push-branch"}
        positional = [a for a in argv[1:] if not a.startswith("--")]
        if len(positional) < 2 or flags - known or (
                {"--push-ledger", "--no-push-ledger"} <= flags) or (
                {"--push-branch", "--no-push-branch"} <= flags) or (
                "--push" in flags and flags & {"--no-push-ledger", "--no-push-branch"}):
            print("usage: ticket claim <slug> <title> [--push] [--push-ledger|--no-push-ledger] "
                  "[--push-branch|--no-push-branch]", file=sys.stderr)
            return 2
        push_both = "--push" in flags
        push_ledger = "--no-push-ledger" not in flags
        push_branch = push_both or "--push-branch" in flags
        try:
            print(claim(repo, positional[0], positional[1], push_ledger=push_ledger,
                        push_branch=push_branch))
        except ClaimFailed as exc:
            print(f"claim: {exc}", file=sys.stderr)
            return 1
        return 0
    if cmd == "deliver":
        positional = [a for a in argv[1:] if not a.startswith("--")]
        if not positional:
            print("usage: ticket deliver <ticket-id>", file=sys.stderr)
            return 2
        try:
            record = _resolve_claim(repo, positional[0])
            full_slug = _full_slug_of(record)
            branch = _branch_of(record, full_slug)
            title = _title_of(record, full_slug)
            docs = _read_ticket_docs(repo, full_slug, branch)
            if "status.md" not in docs:
                raise FileNotFoundError(f"no status.md found for {full_slug!r}")
            status = layout.parse_fields(docs["status.md"]).get("status", "")
            if status != "review-ready":
                print(
                    f"deliver: {full_slug!r} is at status {status!r}, not "
                    "'review-ready' — nothing delivered",
                    file=sys.stderr,
                )
                return 1
            print(deliver_squash(repo, branch, full_slug, title))
            return 0
        except (FileNotFoundError, RuntimeError) as exc:
            print(f"deliver: {exc}", file=sys.stderr)
            return 1
    if cmd == "deliver-commit":
        positional = [a for a in argv[1:] if not a.startswith("--")]
        if len(positional) < 3:
            print(
                "usage: ticket deliver-commit <branch> <slug> <title>", file=sys.stderr
            )
            return 2
        branch, slug, title = positional[0], positional[1], positional[2]
        print(json.dumps(deliver_commit(repo, branch, slug, title)))
        return 0
    if cmd == "deliver-publish":
        positional = [a for a in argv[1:] if not a.startswith("--")]
        if len(positional) < 2:
            print("usage: ticket deliver-publish <slug> <branch>", file=sys.stderr)
            return 2
        slug, branch = positional[0], positional[1]
        deliver_publish(repo, slug, branch)
        print(json.dumps({"slug": slug, "branch": branch, "published": True}))
        return 0
    if cmd == "deliver-batch":
        positional = [a for a in argv[1:] if not a.startswith("--")]
        if len(positional) < 2:
            print(
                "usage: ticket deliver-batch <batch-branch> <members.json>",
                file=sys.stderr,
            )
            return 2
        batch_branch, members_path = positional[0], positional[1]
        members = json.loads(Path(members_path).read_text(encoding="utf-8"))
        for subject in deliver_squash_batch(repo, batch_branch, members):
            print(subject)
        return 0
    if cmd == "ensure-branch":
        push = "--push" in argv
        ensure_tickets_branch(repo, push=push)
        return 0
    if cmd == "migrate":
        push = "--push" in argv
        count = migrate(repo, push=push)
        print(f"migrated {count} ledger event(s)")
        return 0
    if cmd == "next-number":
        if not fetch_holders(repo):
            print("next-number: could not fetch from origin; the number may be stale",
                  file=sys.stderr)
        print(format_number(next_number(repo)))
        return 0
    if cmd == "list-json":
        print(json.dumps(list_tickets(repo)))
        return 0
    if cmd in ("cancel", "abandon", "reopen"):
        push = "--push" in argv
        positional = [a for a in argv[1:] if not a.startswith("--")]
        if not positional:
            print(f"usage: ticket {cmd} <ticket-id> [--push]", file=sys.stderr)
            return 2
        fn = {"cancel": cancel, "abandon": abandon, "reopen": reopen}[cmd]
        print(fn(repo, positional[0], push=push))
        return 0
    print(f"unknown command {cmd!r}", file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(_main(sys.argv[1:]))
