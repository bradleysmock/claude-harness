"""Find the trusted copy of a graded directory (ticket 0098).

A ticket build is graded in its own worktree, and anything in that worktree,
its ``.git`` file included, can be rewritten by the build. Grading
configuration therefore comes from a directory the graded side cannot redirect:

- R, the anchor: ``$CLAUDE_PROJECT_DIR`` when set, else the server's working
  directory at startup. Neither ``project_root`` nor ``directory`` changes it.
- M, R's main checkout: the parent of R's ``--git-common-dir`` when that parent
  is a checkout of the same repository, else R's own top level (a bare
  repository or a submodule).
- T, the trusted directory for a graded ``directory``: its counterpart under M,
  found through ``git -C M worktree list`` (which git keeps in M's common
  directory), never through ``directory``'s own ``.git`` entry.

Every git call takes an argument list and a timeout.
"""

from __future__ import annotations

import os
import subprocess
from dataclasses import dataclass
from pathlib import Path

from lib import settings
from lib.worktrees import DEFAULT_ROOT, FALLBACK_ROOT

#: Seconds any one git call may take.
GIT_TIMEOUT = 30
#: Base branches, as full refs read in M.
BASE_REFS = ("refs/heads/main", "refs/heads/master")
#: Worktree roots the harness uses when none is configured.
_DEFAULT_ROOTS = (DEFAULT_ROOT, FALLBACK_ROOT)


class TrustError(Exception):
    """git could not establish the trusted directory; the run must not proceed."""


@dataclass(frozen=True)
class Checkout:
    """One entry of M's worktree list."""

    path: Path
    #: The record name under ``<common>/worktrees/``, or ``main`` for M itself.
    record: str
    #: The checkout's ``HEAD`` as M's records hold it (None when unborn or detached-unknown).
    head: str | None
    #: The branch it has checked out, from M's list (None when detached; ticket 0105).
    branch: str | None = None


@dataclass(frozen=True)
class Anchor:
    """R, M and M's common git directory; ``main`` and ``common_dir`` are None outside git."""

    root: Path
    main: Path | None
    common_dir: Path | None


@dataclass(frozen=True)
class Trust:
    """Where a graded directory's grading configuration comes from."""

    directory: Path
    #: The directory configuration is read from.
    t: Path
    #: False when ``directory`` is in git but outside M and its worktrees.
    trusted: bool
    #: ``t`` relative to M's top level; None without M.
    offset: Path | None = None
    #: The checkout ``directory`` belongs to, from M's list; None without one.
    checkout: Checkout | None = None
    main: Path | None = None
    common_dir: Path | None = None

    @property
    def branch(self) -> str | None:
        """The graded checkout's branch, whose retired tests the gate drops and
        the stamp covers (ticket 0105); None without a checkout or when detached."""
        return self.checkout.branch if self.checkout is not None else None


def _git(cwd: Path, *args: str) -> subprocess.CompletedProcess[str]:
    try:
        return subprocess.run(
            ["git", "-C", str(cwd), *args],
            capture_output=True, text=True, check=False, timeout=GIT_TIMEOUT,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise TrustError(f"git {' '.join(args)} could not run in {cwd}: {exc}") from exc


def _out(cwd: Path, *args: str) -> str | None:
    """stdout of a git call, or None when git says no (not a repository, unborn ref)."""
    proc = _git(cwd, *args)
    return proc.stdout.strip() if proc.returncode == 0 else None


def _toplevel(path: Path) -> Path | None:
    top = _out(path, "rev-parse", "--show-toplevel")
    return Path(top).resolve() if top else None


def _common(path: Path) -> Path | None:
    common = _out(path, "rev-parse", "--git-common-dir")
    return (path / common).resolve() if common else None


def anchor(root: Path | str | None = None) -> Anchor:
    """The anchor for this server: R, M and M's common git directory."""
    if root is None:
        root = os.environ.get("CLAUDE_PROJECT_DIR") or os.getcwd()
    r = Path(root).resolve()
    common = _common(r)
    if common is None:
        return Anchor(root=r, main=None, common_dir=None)
    candidate = common.parent
    if _toplevel(candidate) == candidate and _common(candidate) == common:
        return Anchor(root=r, main=candidate, common_dir=common)
    return Anchor(root=r, main=_toplevel(r), common_dir=common)


def _records(common: Path) -> dict[Path, str]:
    """Checkout path → record name, from ``<common>/worktrees/*/gitdir``."""
    names: dict[Path, str] = {}
    base = common / "worktrees"
    if not base.is_dir():
        return names
    for record in base.iterdir():
        try:
            gitdir = (record / "gitdir").read_text(encoding="utf-8").strip()
        except OSError:
            continue
        # git 2.48+ may write the path relative to the record (worktree.useRelativePaths).
        names[(record / gitdir).resolve().parent] = record.name
    return names


def checkouts(a: Anchor) -> list[Checkout]:
    """M first, then each linked worktree M's list records; TrustError if unreadable."""
    if a.main is None or a.common_dir is None:
        return []
    proc = _git(a.main, "worktree", "list", "--porcelain", "-z")
    if proc.returncode != 0:
        raise TrustError(f"git worktree list failed in {a.main}: {proc.stderr.strip()}")
    names = _records(a.common_dir)
    found: list[Checkout] = []
    fields: dict[str, str] = {}
    for token in proc.stdout.split("\0"):
        if token:
            key, _, value = token.partition(" ")
            fields[key] = value
            continue
        if "worktree" in fields and "bare" not in fields:
            path = Path(fields["worktree"]).resolve()
            record = "main" if path == a.main else names.get(path, "")
            head = fields.get("HEAD") or None
            if head is not None and not head.strip("0"):
                head = None  # an unborn worktree reports the all-zero object id
            ref = fields.get("branch", "")
            branch = ref.removeprefix("refs/heads/") if ref.startswith("refs/heads/") else None
            found.append(Checkout(path=path, record=record, head=head, branch=branch))
        fields = {}
    found.sort(key=lambda c: c.path != a.main)
    return found


def _inside(path: Path, parent: Path) -> bool:
    return path == parent or parent in path.parents


def _in_git(directory: Path) -> bool:
    return any((p / ".git").exists() for p in (directory, *directory.parents))


def _worktree_roots(main: Path, directory: Path) -> list[Path]:
    """Every worktree root M's project directories between M and ``directory`` could use."""
    roots: list[Path] = []
    for project in (directory, *directory.parents):
        if not _inside(project, main):
            break
        roots += [project / name for name in _DEFAULT_ROOTS]
        try:
            configured = settings.load_worktree_dir(project, use_local=False)
        except settings.SettingsError:
            configured = None
        if configured:
            roots.append((project / configured).resolve())
    return roots


def resolve(a: Anchor, directory: Path | str) -> Trust:
    """The trusted directory for ``directory``; TrustError when it cannot be trusted."""
    d = Path(directory).resolve()
    listed = checkouts(a)
    if a.main is None or not listed:
        return Trust(directory=d, t=d, trusted=not _in_git(d))
    containing = [c for c in listed if _inside(d, c.path)]
    if not containing:
        return Trust(directory=d, t=d, trusted=not _in_git(d))
    own = max(containing, key=lambda c: len(c.path.parts))
    offset = d.relative_to(own.path)
    t = (a.main / offset).resolve()
    if own.path == a.main and d != a.main:
        # A directory M holds but that is not M's own project: a worktree whose
        # record was pruned, under a default, configured or detected root. Worktree
        # roots are git-ignored (the harness adds them to info/exclude), so an
        # ignored path is refused too; a new, untracked project is not ignored.
        # (Chosen over the `ls-tree` check in solution.md: an untracked new
        # project, or an unborn HEAD, must still grade normally.)
        stray = [r for r in _worktree_roots(a.main, d) if _inside(d, r) and d != r]
        ignored = _git(a.main, "check-ignore", "-q", "--", str(d))
        if ignored.returncode not in (0, 1):
            raise TrustError(
                f"git check-ignore failed for {d} in {a.main}: {ignored.stderr.strip()}")
        if stray or ignored.returncode == 0:
            where = f"the worktree root {stray[0]}" if stray else "a path the main checkout ignores"
            raise TrustError(
                f"{d} is inside {where} but no worktree M lists holds it "
                "(was its record pruned?); its configuration cannot be trusted"
            )
    for other in listed:
        if other.path != a.main and _inside(t, other.path):
            raise TrustError(
                f"the trusted copy of {d} would be {t}, inside the worktree {other.path}"
            )
    return Trust(
        directory=d, t=t, trusted=True, offset=offset, checkout=own,
        main=a.main, common_dir=a.common_dir,
    )


def base_commit(trust: Trust) -> str | None:
    """The merge base of the graded checkout's recorded ``HEAD`` and M's base branch."""
    if trust.main is None or trust.checkout is None or not trust.checkout.head:
        return None
    for ref in BASE_REFS:
        if _out(trust.main, "rev-parse", "--verify", "--quiet", ref):
            return _out(trust.main, "merge-base", trust.checkout.head, ref)
    return None
