"""The one writer of ``<git common dir>/info/exclude`` (ticket 0110). Stdlib only.

Every read-modify-write holds an exclusive ``fcntl.flock`` on
``<common>/harness/exclude.lock`` (not ``info/exclude.lock``, which git treats
as its own lock on the file) and replaces the file atomically, so concurrent
writers never lose a line and a reader sees the old file or the new one.
"""
from __future__ import annotations

import contextlib
import fcntl
import os
import stat
import subprocess
import tempfile
from collections.abc import Iterable, Iterator
from pathlib import Path

_GIT_TIMEOUT = 30


class GitExcludeError(Exception):
    """The git common directory cannot be resolved."""


def _common_dir(repo: Path) -> Path:
    try:
        proc = subprocess.run(
            ["git", "-C", str(repo), "rev-parse", "--path-format=absolute", "--git-common-dir"],
            capture_output=True, text=True, check=False, timeout=_GIT_TIMEOUT,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise GitExcludeError(f"git rev-parse failed in {repo}: {exc}") from exc
    if proc.returncode != 0 or not proc.stdout.strip():
        raise GitExcludeError(f"git rev-parse failed in {repo}: {proc.stderr.strip()}")
    return Path(proc.stdout.strip())


def _target(common: Path) -> Path:
    return (common / "info" / "exclude").resolve()


def exclude_path(repo: Path) -> Path:
    """``<common>/info/exclude`` for ``repo``, resolved through any symlink."""
    return _target(_common_dir(repo))


def _lines(text: str) -> list[str]:
    """Whole ``\n``-delimited lines, so lines the harness did not write come
    back byte for byte (``str.splitlines`` also splits on ``\r``, ``\f``, ...)."""
    parts = text.split("\n")
    return parts[:-1] if parts and parts[-1] == "" else parts


@contextlib.contextmanager
def _locked(common: Path) -> Iterator[None]:
    lock = common / "harness" / "exclude.lock"
    lock.parent.mkdir(parents=True, exist_ok=True)
    with open(lock, "a", encoding="utf-8") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(handle, fcntl.LOCK_UN)


def _read(path: Path) -> str:
    try:
        # No newline translation; surrogateescape keeps non-UTF-8 bytes intact.
        return path.read_bytes().decode("utf-8", errors="surrogateescape")
    except FileNotFoundError:
        return ""


def _default_mode() -> int:
    umask = os.umask(0)  # Python has no read-only umask getter: set and restore
    os.umask(umask)
    return 0o666 & ~umask


def replace_atomically(path: Path, text: str) -> None:
    """Write ``text`` to ``path`` through a temporary file in its directory and
    ``os.replace``, keeping an existing file's permission bits."""
    try:
        mode = stat.S_IMODE(os.stat(path).st_mode)
    except FileNotFoundError:
        mode = _default_mode()
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", errors="surrogateescape", newline="") as handle:
            handle.write(text)
        os.chmod(temp, mode)
        os.replace(temp, path)
    except BaseException:
        Path(temp).unlink(missing_ok=True)
        raise


def _trim_trailing_spaces(line: str) -> str:
    """Git's ``trim_trailing_spaces`` (``dir.c``): drop the trailing spaces, but
    not one escaped by a backslash; a backslash escapes whatever follows it."""
    end, i = 0, 0
    while i < len(line):
        if line[i] == "\\":
            i += 2  # the backslash and the character it escapes both stay
            end = min(i, len(line))
            continue
        i += 1
        if line[i - 1] != " ":
            end = i
    return line[:end]


def _normalized(line: str, first: bool) -> str:
    """``line`` as git reads it from the file: a UTF-8 BOM is skipped at the start
    of the file only, then one trailing CR is dropped, then trailing spaces."""
    if first:
        line = line.removeprefix("\ufeff")
    return _trim_trailing_spaces(line.removesuffix("\r"))


def _checked(lines: Iterable[str]) -> list[str]:
    wanted = list(lines)
    for line in wanted:
        if not line or "\n" in line or "\r" in line:
            raise ValueError(f"not a single exclude line: {line!r}")
        # first=True is the strictest reading (it also strips a BOM), so a line
        # passes only if git reads it as written wherever it lands in the file.
        if _normalized(line, first=True) != line:
            raise ValueError(f"git would not read the exclude line as written: {line!r}")
    return wanted


def add(repo: Path, lines: Iterable[str]) -> list[str]:
    """Append each of ``lines`` git does not already read in the file; return those added."""
    wanted = _checked(lines)
    common = _common_dir(repo)
    path = _target(common)
    with _locked(common):
        text = _read(path)
        present = {_normalized(line, i == 0) for i, line in enumerate(_lines(text))}
        added = [line for line in dict.fromkeys(wanted) if line not in present]
        if added:
            separator = "" if not text or text.endswith("\n") else "\n"
            replace_atomically(path, text + separator + "".join(f"{line}\n" for line in added))
    return added


def remove(repo: Path, lines: Iterable[str]) -> list[str]:
    """Drop every line git reads as one of ``lines``; return those removed.

    Kept lines are written back unchanged. A BOM-prefixed line that was not first
    and becomes first is kept as written, so git then reads it without the BOM:
    only a hand edit puts a BOM mid-file, and rewriting its bytes would be worse."""
    unwanted = set(_checked(lines))
    common = _common_dir(repo)
    path = _target(common)
    with _locked(common):
        if not path.exists():
            return []
        kept, removed = [], []
        for i, line in enumerate(_lines(_read(path))):
            if (normal := _normalized(line, i == 0)) in unwanted:
                removed.append(normal)
            else:
                kept.append(line)
        if removed:
            replace_atomically(path, "".join(f"{line}\n" for line in kept))
    return list(dict.fromkeys(removed))
