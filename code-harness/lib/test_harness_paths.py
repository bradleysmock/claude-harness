"""Map a gated directory onto the main checkout for test-harness artifacts (ticket 0093).

test-harness keeps its state in ``<project>/.test-harness/``. A build gates a
directory G that may sit in a linked worktree, where any file can be rewritten,
so the frozen-net gate and the handoff both need to find the main checkout M
and the project directories whose artifacts apply to G:

- T, G's checkout top level (``git -C G rev-parse --show-toplevel``);
- M, the parent of the shared git directory (``--git-common-dir``);
- the candidate projects: G's counterpart under M and each ancestor up to M.

In a linked worktree, trust comes from git history: the manifest that counts
is the blob committed at the merge base of G's ``HEAD`` and the base branch
(``refs/heads/main``, else ``refs/heads/master``, read in M). Every path here
is ``Path.resolve()``d; every subprocess takes an argument list.
"""

from __future__ import annotations

import stat
import subprocess
from dataclasses import dataclass
from pathlib import Path

#: The frozen-net manifest, relative to a project directory.
MANIFEST_REL = ".test-harness/frozen-net.txt"
#: Errors that mean "no such file here": gone, a directory in its place, or a
#: file where one of its parent directories should be.
ABSENT = (FileNotFoundError, IsADirectoryError, NotADirectoryError)
#: Base branches, as full refs: a bare ``main`` would resolve a same-named tag first.
BASE_REFS = ("refs/heads/main", "refs/heads/master")


class LayoutError(Exception):
    """git could not map the gated directory, or the base commit is unavailable.

    ``top`` is G's checkout top level when git found it before failing."""

    def __init__(self, message: str, top: Path | None = None) -> None:
        super().__init__(message)
        self.top = top


@dataclass(frozen=True)
class Layout:
    gated: Path
    gated_top: Path
    main: Path
    #: G's counterpart under M first, then each ancestor up to and including M.
    candidates: tuple[Path, ...]
    in_worktree: bool

    def in_gated(self, project: Path) -> Path:
        """``project`` (a candidate under M) as the same directory in G's checkout."""
        return self.gated_top / project.relative_to(self.main)


def _git(cwd: Path, *args: str) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, check=False)


def _text(data: bytes | str) -> str:
    """Decode git output; ``str`` passes through (a test double may return text)."""
    return data if isinstance(data, str) else data.decode("utf-8", "surrogateescape")


def _out(cwd: Path, *args: str) -> str:
    """stdout of a git command that must succeed, else :class:`LayoutError`."""
    try:
        result = _git(cwd, *args)
    except OSError as exc:
        raise LayoutError(f"git {' '.join(args)} could not run: {exc}") from exc
    if result.returncode != 0:
        detail = _text(result.stderr).strip()
        raise LayoutError(f"git {' '.join(args)} failed in {cwd}: {detail}")
    return _text(result.stdout).strip()


def resolve(gated: Path | str) -> Layout:
    """The layout for ``gated``; :class:`LayoutError` when git fails or M is not a checkout."""
    gated_path = Path(gated).resolve()
    top = Path(_out(gated_path, "rev-parse", "--show-toplevel")).resolve()
    common = Path(_out(gated_path, "rev-parse", "--git-common-dir"))
    if not common.is_absolute():
        common = gated_path / common
    main = common.resolve().parent
    try:
        main_top = Path(_out(main, "rev-parse", "--show-toplevel")).resolve()
    except LayoutError as exc:
        raise LayoutError(f"the shared git directory's parent {main} is not a checkout: {exc}", top) from exc
    if main_top != main:
        raise LayoutError(f"the shared git directory's parent {main} is not a checkout top level", top)
    try:
        offset = gated_path.relative_to(top)
    except ValueError as exc:
        raise LayoutError(f"{gated_path} is not inside its top level {top}", top) from exc
    counterpart = main / offset
    candidates = [counterpart, *counterpart.parents]
    candidates = candidates[: candidates.index(main) + 1]
    return Layout(gated_path, top, main, tuple(candidates), in_worktree=top != main)


def manifest_near(gated: Path | str, top: Path | None = None) -> bool:
    """Whether a manifest exists in ``gated`` or an ancestor up to ``top``: the
    condition for reporting a layout failure at all (FR-2). When git failed
    before finding the top level, the walk goes to the filesystem root."""
    start = Path(gated).resolve()
    chain = [start, *start.parents]
    if top is not None and top in chain:
        chain = chain[: chain.index(top) + 1]
    return any(_maybe_file(directory / MANIFEST_REL) for directory in chain)


def is_regular_file(path: Path) -> bool:
    """Whether ``path`` is a regular file; False when absent. A permission
    failure is raised, not hidden: ``Path.is_file`` raises it on Python 3.10
    but returns False on newer versions, so callers probe through ``stat``."""
    try:
        return stat.S_ISREG(path.stat().st_mode)
    except ABSENT:
        return False


def _maybe_file(path: Path) -> bool:
    """Whether ``path`` is, or may be, a file: an unreadable directory counts,
    so a manifest it might hold is reported rather than ignored."""
    try:
        return is_regular_file(path)
    except PermissionError:
        return True


def base_commit(layout: Layout) -> str:
    """The merge base of G's ``HEAD`` and the base branch, as a SHA (FR-3)."""
    for ref in BASE_REFS:
        probe = _git(layout.main, "rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}")
        if probe.returncode == 0:
            base = _text(probe.stdout).strip()
            break
    else:
        raise LayoutError("neither refs/heads/main nor refs/heads/master exists in the main checkout")
    head = _out(layout.gated, "rev-parse", "--verify", "HEAD^{commit}")
    return _out(layout.main, "merge-base", head, base)


def repo_path(layout: Layout, path: Path) -> str:
    """``path`` (under M) as a repository path, ``/``-separated."""
    return path.relative_to(layout.main).as_posix()


def read_blob(main: Path, commit: str, path: str) -> bytes | None:
    """``commit:path`` with checkout filters applied, or None when the commit lacks it."""
    spec = f"{commit}:{path}"
    try:
        present = _git(main, "cat-file", "-e", spec)
    except OSError as exc:
        raise LayoutError(f"git cat-file could not run: {exc}") from exc
    if present.returncode != 0:
        return None
    try:
        blob = _git(main, "cat-file", "--filters", spec)
    except OSError as exc:
        raise LayoutError(f"git cat-file could not run: {exc}") from exc
    if blob.returncode != 0:
        raise LayoutError(f"git cat-file --filters {spec} failed: {_text(blob.stderr).strip()}")
    return blob.stdout
