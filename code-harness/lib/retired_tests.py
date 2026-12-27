"""Tests the lead retired on purpose (ticket 0105). Stdlib only.

``<T>/.harness/retired-tests.json`` (T: the main checkout's project dir) lists,
per branch, concrete test ids a ticket deletes on purpose, each with the lead's
reason. The test gates drop exactly those ids from ``TEST_REMOVED`` for that
branch; the stamp's grading hash covers the branch's entries. Only the
``ticket.py retire-tests`` command writes it, on the lead's instruction, and
delivery, cancel and abandon clear it.

This is not a boundary against a build with a shell, which could run the
command itself or repoint its worktree's HEAD; the audit log records each change.
"""
from __future__ import annotations

import contextlib
import fcntl
import hashlib
import json
import os
import subprocess
import tempfile
from collections.abc import Iterable, Iterator
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path

REL = Path(".harness") / "retired-tests.json"
LOCK_REL = Path(".harness") / "retired-tests.lock"
FORMAT = "retired-tests/1"
_FIELDS = ("branch", "test", "reason", "by", "at")
_GIT_TIMEOUT = 30


class RetiredTestsError(Exception):
    """The file cannot be read or the request is refused."""


@dataclass(frozen=True)
class Entry:
    branch: str
    test: str
    reason: str
    by: str
    at: str


def load(t: Path) -> list[Entry]:
    """Every entry in ``t``'s file; [] when there is none."""
    path = Path(t) / REL
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return []
    except (OSError, UnicodeDecodeError) as exc:
        raise RetiredTestsError(f"{path}: cannot be read: {exc}") from exc
    try:
        data = json.loads(text)
    except ValueError as exc:
        raise RetiredTestsError(f"{path}: not JSON: {exc}") from exc
    if not isinstance(data, dict) or data.get("format") != FORMAT:
        raise RetiredTestsError(f"{path}: not a {FORMAT} file")
    raw = data.get("entries")
    if not isinstance(raw, list):
        raise RetiredTestsError(f"{path}: `entries` is not a list")
    entries: list[Entry] = []
    for number, item in enumerate(raw, start=1):
        if not isinstance(item, dict) or not all(isinstance(item.get(k), str) for k in _FIELDS):
            raise RetiredTestsError(f"{path}: entry {number} needs string fields {', '.join(_FIELDS)}")
        entries.append(Entry(**{k: item[k] for k in _FIELDS}))
    return entries


def for_branch(entries: Iterable[Entry], branch: str | None) -> dict[str, str]:
    """``{test id: reason}`` for ``branch``; {} for None."""
    if branch is None:
        return {}
    return {e.test: e.reason for e in entries if e.branch == branch}


def digest_for(t: Path, branch: str | None) -> bytes:
    """What the stamp's grading hash adds for ``branch``: its sorted
    ``(test, reason)`` pairs. Raises :class:`RetiredTestsError` on a bad file."""
    pairs = sorted(for_branch(load(t), branch).items())
    return hashlib.sha256(json.dumps(pairs).encode("utf-8")).digest()


@contextlib.contextmanager
def _locked(t: Path) -> Iterator[None]:
    lock = Path(t) / LOCK_REL
    lock.parent.mkdir(parents=True, exist_ok=True)
    with open(lock, "a", encoding="utf-8") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(handle, fcntl.LOCK_UN)


def _write(t: Path, entries: list[Entry]) -> None:
    payload = {"format": FORMAT, "entries": [asdict(e) for e in entries]}
    _replace(Path(t) / REL, json.dumps(payload, indent=1, sort_keys=True) + "\n")


def _replace(path: Path, text: str) -> None:
    """Write ``text`` to ``path`` atomically: a reader sees the old or the new file."""
    fd, temp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
        os.replace(temp, path)
    except BaseException:
        Path(temp).unlink(missing_ok=True)
        raise


def check_reason(reason: str) -> str:
    if not reason.strip() or "\n" in reason or "\r" in reason:
        raise RetiredTestsError("the reason must be one non-empty line")
    return reason.strip()


def add(t: Path, branch: str, tests: Iterable[str], reason: str, by: str) -> list[Entry]:
    """Retire ``tests`` (concrete ids) for ``branch``; a test already retired
    there takes the new reason. Returns the entries added."""
    reason = check_reason(reason)
    at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    new = [Entry(branch, test, reason, by, at) for test in dict.fromkeys(tests)]
    ids = {e.test for e in new}
    with _locked(t):
        kept = [e for e in load(t) if not (e.branch == branch and e.test in ids)]
        _write(t, kept + new)
    return new


def clear(t: Path, branch: str) -> int:
    """Remove ``branch``'s entries; how many there were. No file: nothing."""
    # Checked before locking: _locked would create .harness/ and the lock file
    # in a checkout that never retired anything.
    if not (Path(t) / REL).exists():
        return 0
    with _locked(t):
        entries = load(t)
        kept = [e for e in entries if e.branch != branch]
        if len(kept) != len(entries):
            _write(t, kept)
    return len(entries) - len(kept)


def ensure_ignored(main: Path) -> None:
    """Make git ignore ``.harness/`` in the main checkout ``main``, through
    ``<common>/info/exclude`` when nothing else does; refuse if it still is not."""
    if _ignored(main):
        return
    common = _git(main, "rev-parse", "--path-format=absolute", "--git-common-dir")
    prefix = _git(main, "rev-parse", "--show-prefix")
    if not common or prefix is None:
        raise RetiredTestsError(f"{main} is not in a git checkout")
    entry = f"/{prefix}.harness/"  # the prefix is "" at the top level, else "app/"
    exclude = Path(common) / "info" / "exclude"
    exclude.parent.mkdir(parents=True, exist_ok=True)
    with _locked(main):
        text = exclude.read_text(encoding="utf-8") if exclude.exists() else ""
        if entry not in text.splitlines():
            separator = "" if not text or text.endswith("\n") else "\n"
            _replace(exclude, f"{text}{separator}{entry}\n")
    if not _ignored(main):
        raise RetiredTestsError(f"{main}/.harness is tracked or still not ignored by git")


def _git(main: Path, *args: str) -> str | None:
    """``git -C main <args>``'s stripped output, None when it fails."""
    try:
        proc = subprocess.run(["git", "-C", str(main), *args], capture_output=True, text=True,
                              check=False, timeout=_GIT_TIMEOUT)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise RetiredTestsError(f"git {args[0]} failed in {main}: {exc}") from exc
    return proc.stdout.strip() if proc.returncode == 0 else None


def _ignored(main: Path) -> bool:
    ignored = _git(main, "check-ignore", "-q", (REL.parent / "probe").as_posix()) is not None
    tracked = _git(main, "ls-files", "--", REL.parent.as_posix())
    return ignored and tracked == ""  # None (ls-files failed) counts as not ignored


# ── expansion against the baseline ───────────────────────────────────────────

def _matches(pattern: str, test: str, language: str) -> bool:
    if test == pattern:
        return True
    if language == "python":
        return (test.startswith(pattern + "[")           # parametrised cases
                or test.startswith(pattern + "::")       # a file (or class)
                or test.startswith(pattern.rstrip("/") + "/"))  # a directory
    if language == "go":
        return test.startswith(pattern + "/")            # subtests
    return False


def expand(patterns: Iterable[str], present: Iterable[str], language: str) -> list[str]:
    """The concrete ids ``patterns`` name among ``present``, sorted. Raises
    when a pattern matches nothing."""
    pool = sorted(set(present))
    found: list[str] = []
    for pattern in patterns:
        matched = [test for test in pool if _matches(pattern, test, language)]
        if not matched:
            raise RetiredTestsError(repr(pattern) + " matches no test the merge-base baseline records")
        found.extend(matched)
    return sorted(dict.fromkeys(found))


def expand_cached(patterns: Iterable[str], by_language: dict[str, set[str]]) -> list[str]:
    """:func:`expand` across every language's ids; a pattern must match in at
    least one language."""
    found: list[str] = []
    for pattern in patterns:
        matched = [test for language, present in sorted(by_language.items())
                   for test in sorted(present) if _matches(pattern, test, language)]
        if not matched:
            raise RetiredTestsError(repr(pattern) + " matches no test the merge-base baseline records")
        found += matched
    return sorted(dict.fromkeys(found))
