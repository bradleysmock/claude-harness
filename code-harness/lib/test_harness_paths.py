"""Map a gated directory onto the main checkout for test-harness artifacts (tickets 0093, 0104).

test-harness keeps its state in ``<project>/.test-harness/``. A build gates a
directory G that may sit in a linked worktree, where any file can be rewritten,
its ``.git`` file included, so the frozen-net gate and the handoff both need to
find the main checkout M and the project directories whose artifacts apply to G
without asking G's own git metadata:

- the layout comes from a :class:`lib.trusted_root.Trust` (ticket 0098): the one
  the server publishes for the run, else one resolved from the anchor. M, G's
  checkout and its recorded ``HEAD`` all come from M's worktree records;
- the candidate projects are G's counterpart under M and each ancestor up to M.

A directory the trusted repository does not list (a pruned record, an ignored
path, a decoy ``.git``) raises :class:`LayoutError`.

In a linked worktree, trust comes from git history: the manifest that counts
is the blob committed at the merge base of G's recorded ``HEAD`` and the base
branch (``refs/heads/main``, else ``refs/heads/master``, read in M). Every path
here is ``Path.resolve()``d; every subprocess takes an argument list and a timeout.
"""

from __future__ import annotations

import os
import stat
import subprocess
from dataclasses import dataclass
from pathlib import Path

from lib import gate_stamp, trusted_root

#: The frozen-net manifest, relative to a project directory.
MANIFEST_REL = ".test-harness/frozen-net.txt"
#: Errors that mean "no such file here": gone, a directory in its place, or a
#: file where one of its parent directories should be.
ABSENT = (FileNotFoundError, IsADirectoryError, NotADirectoryError)
#: Base branches, as full refs: a bare ``main`` would resolve a same-named tag first.
#: Shared with :mod:`lib.trusted_root` so both base lookups agree.
BASE_REFS = trusted_root.BASE_REFS
#: Seconds any one git call may take.
GIT_TIMEOUT = 60


class LayoutError(Exception):
    """git could not map the gated directory, or the base commit is unavailable.

    ``top`` is G's checkout top level when git found it before failing."""

    def __init__(self, message: str, top: Path | None = None, main: Path | None = None) -> None:
        super().__init__(message)
        self.top = top
        #: The trusted main checkout, when the anchor found one.
        self.main = main


@dataclass(frozen=True)
class Layout:
    gated: Path
    gated_top: Path
    main: Path
    #: G's counterpart under M first, then each ancestor up to and including M.
    candidates: tuple[Path, ...]
    in_worktree: bool
    #: G's ``HEAD`` as M's worktree records hold it; None when unborn or unknown.
    head: str | None = None

    def in_gated(self, project: Path) -> Path:
        """``project`` (a candidate under M) as the same directory in G's checkout."""
        return self.gated_top / project.relative_to(self.main)


def _git(cwd: Path, *args: str) -> subprocess.CompletedProcess[bytes]:
    try:
        return subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, check=False,
                              timeout=GIT_TIMEOUT)
    except subprocess.TimeoutExpired as exc:
        raise OSError(f"timed out after {GIT_TIMEOUT}s") from exc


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


def _git_top(path: Path) -> Path | None:
    """The nearest directory at or above ``path`` holding a ``.git`` entry: a
    filesystem fact that bounds the manifest search, never trusted for layout."""
    for candidate in (path, *path.parents):
        if os.path.lexists(candidate / ".git"):
            return candidate
    return None


def resolve(gated: Path | str, trust: trusted_root.Trust | None = None) -> Layout:
    """The layout for ``gated`` (FR-1, FR-2); :class:`LayoutError` when the
    trusted repository does not list the checkout holding it.

    ``trust`` is used when it was resolved for ``gated`` itself; otherwise one is
    resolved from ``trust``'s main checkout, or from the anchor."""
    gated_path = Path(gated).resolve()
    top = _git_top(gated_path)
    known_main = trust.main if trust is not None else None
    if trust is None or trust.directory != gated_path:
        try:
            if known_main is not None:
                anchor = trusted_root.Anchor(root=known_main, main=known_main,
                                             common_dir=trust.common_dir if trust else None)
            else:
                anchor = trusted_root.anchor()
            known_main = anchor.main
            trust = trusted_root.resolve(anchor, gated_path)
        except trusted_root.TrustError as exc:
            raise LayoutError(f"the trusted layout for {gated_path} is unavailable: {exc}",
                              top, known_main) from exc
    if not trust.trusted or trust.main is None or trust.checkout is None or trust.offset is None:
        raise LayoutError(
            f"{gated_path} is not in a checkout the trusted repository lists", top, known_main)
    nested = gate_stamp.nested_repository(gated_path, trust.checkout.path)
    if nested is not None:
        raise LayoutError(
            f"{gated_path} is inside {nested}, a submodule or nested repository of "
            f"{trust.checkout.path}", top, known_main)
    main = trust.main
    counterpart = trust.t
    candidates = [counterpart, *counterpart.parents]
    candidates = candidates[: candidates.index(main) + 1]
    checkout = trust.checkout
    return Layout(gated_path, checkout.path, main, tuple(candidates),
                  in_worktree=checkout.path != main, head=checkout.head)


def base_tracks_manifest(main: Path) -> bool:
    """Whether M's base branch tracks any frozen-net manifest (FR-4). A git
    failure counts as yes: the caller reports it rather than skipping the gate."""
    for ref in BASE_REFS:
        try:
            probe = _git(main, "rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}")
        except OSError:
            return True
        if probe.returncode == 0:
            break
    else:
        return False
    try:
        listing = _git(main, "ls-tree", "-r", "-z", "--name-only", ref)
    except OSError:
        return True
    if listing.returncode != 0:
        return True
    return any(is_manifest_path(name) for name in _text(listing.stdout).split("\0"))


def is_manifest_path(name: str) -> bool:
    """Whether repository path ``name`` is a frozen-net manifest, at the top level
    or in a project below it."""
    return name == MANIFEST_REL or name.endswith("/" + MANIFEST_REL)


def own_base_tracks_manifest(top: Path) -> bool:
    """Whether the base branch of the repository holding ``top`` tracks a
    frozen-net manifest (FR-4, when no trusted main is known). That repository
    is found through ``top``'s own ``.git``, which is not trusted: it is used
    only to report a TOOL_ERROR, never to pass. Any git failure counts as yes."""
    try:
        found = _git(top, "rev-parse", "--path-format=absolute", "--git-common-dir")
    except OSError:
        return True
    if found.returncode != 0:
        return True
    common = Path(_text(found.stdout).strip())
    if common.name != ".git":
        return True  # a bare or unusual layout: cannot tell, so do not pass
    return base_tracks_manifest(common.parent)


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
    """The merge base of G's recorded ``HEAD`` and the base branch, as a SHA (FR-3)."""
    for ref in BASE_REFS:
        probe = _git(layout.main, "rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}")
        if probe.returncode == 0:
            base = _text(probe.stdout).strip()
            break
    else:
        raise LayoutError("neither refs/heads/main nor refs/heads/master exists in the main checkout")
    if not layout.head:
        raise LayoutError(f"the worktree holding {layout.gated} has no commit")
    return _out(layout.main, "merge-base", layout.head, base)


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
