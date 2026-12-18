"""Where ticket and batch worktrees live (ticket 0086).

The single place that computes worktree paths. Everything is anchored on the
*main* checkout's project dir (main worktree root plus the monorepo offset).
Existing worktrees are found only through git; the `[worktrees] dir` setting
only decides where new ones are created. Stdlib only — the Stop hook and the
autopilot watcher load this standalone.
"""
from __future__ import annotations

import os
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path

from lib import settings, weland_paths

#: CLI exit code for "no worktree for that branch" — distinct from errors, so a
#: read path can fall back on a miss without swallowing a real failure.
EXIT_MISS = 3

DEFAULT_ROOT = weland_paths.WORKTREE_ROOT
FALLBACK_ROOT = weland_paths.WORKTREE_FALLBACK_ROOT
_HARNESS_PREFIXES = weland_paths.WORKTREE_BRANCH_PREFIXES
_COMPONENT = re.compile(r"[A-Za-z0-9._-]+")
_RESERVED = set(weland_paths.RESERVED_NAMES)
_JUNK = {".DS_Store", "Thumbs.db", "desktop.ini"}


class WorktreeError(RuntimeError):
    """An invalid worktree root, or git refused to create a worktree."""


@dataclass(frozen=True)
class Entry:
    path: Path
    branch: str | None
    prunable: bool


def _git(cwd: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "-C", str(cwd), *args], capture_output=True, text=True, check=False
    )


def _git_out(cwd: Path, *args: str) -> str:
    proc = _git(cwd, *args)
    if proc.returncode != 0:
        raise WorktreeError(f"git {' '.join(args)} failed in {cwd}: {proc.stderr.strip()}")
    return proc.stdout


def branch_map(repo: Path) -> list[Entry]:
    """Every git-listed worktree, main checkout first."""
    entries: list[Entry] = []
    fields: dict[str, str] = {}
    for token in _git_out(repo, "worktree", "list", "--porcelain", "-z").split("\0"):
        if token:
            key, _, value = token.partition(" ")
            fields[key] = value
            continue
        if "worktree" in fields:
            ref = fields.get("branch")
            entries.append(
                Entry(
                    Path(fields["worktree"]),
                    ref.removeprefix("refs/heads/") if ref else None,
                    "prunable" in fields,
                )
            )
        fields = {}
    return entries


def _toplevel(repo: Path) -> Path:
    return Path(_git_out(repo, "rev-parse", "--show-toplevel").strip()).resolve()


def project_offset(repo: Path) -> Path:
    """`repo` relative to its checkout's top level (`.` for a flat repo)."""
    top = _toplevel(repo)
    try:
        return repo.resolve().relative_to(top)
    except ValueError as exc:
        raise WorktreeError(f"{repo} is not inside git top-level {top}") from exc


def main_project_dir(repo: Path, entries: list[Entry] | None = None) -> Path:
    entries = entries if entries is not None else branch_map(repo)
    if not entries:
        raise WorktreeError(f"git lists no worktree for {repo}")
    return (entries[0].path / project_offset(repo)).resolve()


def dir_name(branch: str) -> str:
    """Directory name for a branch: `weland/X` → `X`; any other `/` becomes `-`."""
    if branch.startswith(weland_paths.WORKTREE_BRANCH_PREFIX):
        return weland_paths.worktree_folder(branch)
    return branch.replace("/", "-")


def _inside(path: Path, parent: Path) -> bool:
    return path != parent and path.is_relative_to(parent)


def _check_parts(parts: tuple[str, ...], label: str) -> None:
    if not parts or not parts[0].startswith("."):
        raise WorktreeError(f"{label}: the first component must be hidden (start with '.')")
    for part in parts:
        if part in (".", "..") or not _COMPONENT.fullmatch(part):
            raise WorktreeError(f"{label}: component {part!r} is not allowed")
        if part.casefold() in _RESERVED:
            raise WorktreeError(f"{label}: {part!r} is reserved")


def _tracked(project: Path, rel: str) -> bool:
    return bool(_git_out(project, "ls-files", "--", f":(literal){rel}").strip())


def validate_root(project: Path, value: str) -> str:
    """Return `value` normalized, or raise. Checks the written and resolved forms."""
    project = project.resolve()
    label = f"worktree root {value!r}"
    if not value or os.path.isabs(value):
        raise WorktreeError(f"{label}: must be a relative path inside the project")
    parts = tuple(value.rstrip("/").split("/"))
    _check_parts(parts, label)
    written = "/".join(parts)
    path = project / written
    resolved = path.resolve()
    if resolved != path:
        via = f"{label}: symlink {path} resolves to {resolved}"
        if not _inside(resolved, project):
            raise WorktreeError(f"{via}, outside the project")
        _check_parts(resolved.relative_to(project).parts, via)
    if resolved.exists() and not resolved.is_dir():
        raise WorktreeError(f"{label}: is a file")
    forms = {written}
    if resolved != path:
        forms.add(resolved.relative_to(project).as_posix())
    if any(_tracked(project, form) for form in forms):
        raise WorktreeError(f"{label}: holds tracked files")
    return written


def _collides(project: Path, name: str) -> bool:
    """True when an auto-selected candidate is already used for something else."""
    path = project / name
    if path.is_symlink() and not _inside(path.resolve(), project):
        raise WorktreeError(
            f"worktree root {name!r}: symlink {path} resolves outside the project; "
            "set [worktrees] dir in .weland/config.toml or remove the symlink"
        )
    if not path.exists():
        return False
    if not path.is_dir() or _tracked(project, name):
        return True
    common = _common_dir(project)
    for child in path.iterdir():
        if child.name in _JUNK or not child.is_dir() or not (child / ".git").exists():
            continue
        if _common_dir(child) != common:
            return True
    return False


def _common_dir(checkout: Path) -> Path | None:
    proc = _git(checkout, "rev-parse", "--git-common-dir")
    if proc.returncode != 0:
        return None
    return (checkout / proc.stdout.strip()).resolve()


def _detected_root(project: Path, entries: list[Entry]) -> str | None:
    """The one common parent of existing harness worktrees, if usable."""
    parents = {
        entry.path.resolve().parent
        for entry in entries[1:]
        if entry.branch
        and entry.branch.startswith(_HARNESS_PREFIXES)
        and not entry.prunable
        and entry.path.is_dir()
        and _inside(entry.path.resolve(), project)
    }
    if len(parents) != 1:
        return None
    parent = parents.pop()
    if not _inside(parent, project):
        return None
    try:
        return validate_root(project, parent.relative_to(project).as_posix())
    except WorktreeError:
        return None


def relative_root(repo: Path, *, use_local: bool = True) -> str:
    """The root for new worktrees, relative to the main project dir."""
    entries = branch_map(repo)
    project = main_project_dir(repo, entries)
    configured = settings.load_worktree_dir(project, use_local=use_local)
    if configured is not None:
        return validate_root(project, configured)
    detected = _detected_root(project, entries)
    if detected is not None:
        return detected
    for candidate in (DEFAULT_ROOT, FALLBACK_ROOT):
        if not _collides(project, candidate):
            return validate_root(project, candidate)
    raise WorktreeError(
        f"both {DEFAULT_ROOT!r} and {FALLBACK_ROOT!r} are already in use; "
        "set [worktrees] dir in .weland/config.toml"
    )


def worktree_root(repo: Path, *, use_local: bool = True) -> Path:
    return main_project_dir(repo) / relative_root(repo, use_local=use_local)


def find(
    repo: Path,
    branch: str,
    entries: list[Entry] | None = None,
    project: Path | None = None,
) -> Path | None:
    """Checkout root of the worktree for harness `branch`, or None.

    Only a git-listed, non-main, existing, in-project checkout counts, matched
    by branch, or by directory name when detached (e.g. mid-rebase). Callers
    looping over many branches pass `entries` and `project` once."""
    if not branch.startswith(_HARNESS_PREFIXES):
        return None
    entries = entries if entries is not None else branch_map(repo)
    project = project or main_project_dir(repo, entries)
    usable = [
        entry
        for entry in entries[1:]
        if not entry.prunable
        and entry.path.is_dir()
        and _inside(entry.path.resolve(), project)
    ]
    for entry in usable:
        if entry.branch == branch:
            return entry.path.resolve()
    for entry in usable:
        if entry.branch is None and entry.path.name == dir_name(branch):
            return entry.path.resolve()
    return None


def project_dir(repo: Path, branch: str, entries: list[Entry] | None = None) -> Path | None:
    """The project dir inside the worktree for `branch` (checkout root + offset)."""
    checkout = find(repo, branch, entries)
    return None if checkout is None else checkout / project_offset(repo)


def _ref_exists(repo: Path, ref: str) -> bool:
    return _git(repo, "rev-parse", "--verify", "--quiet", ref).returncode == 0


def _exclude(project: Path, root: str) -> None:
    """Ignore the root through `info/exclude`, anchored at the git top level."""
    offset = project_offset(project)
    pattern = "/" + (offset / root).as_posix() + "/"
    path = project / _git_out(project, "rev-parse", "--git-path", "info/exclude").strip()
    existing = path.read_text(encoding="utf-8") if path.exists() else ""
    if pattern in existing.splitlines():
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    separator = "" if not existing or existing.endswith("\n") else "\n"
    path.write_text(f"{existing}{separator}{pattern}\n", encoding="utf-8")


def create(repo: Path, branch: str, base: str, *, resume: bool = False) -> Path:
    """Return the worktree for `branch`, creating it if necessary.

    Order: an existing worktree; the local branch; (resume only) a tracking
    branch of a fetched `origin/<branch>`; else a new branch from `base`."""
    if not branch.startswith(_HARNESS_PREFIXES):
        raise WorktreeError(f"not a harness branch: {branch!r}")
    name = dir_name(branch)
    if "/" in name or not _COMPONENT.fullmatch(name) or name in (".", ".."):
        raise WorktreeError(f"invalid branch name for a worktree: {branch!r}")
    existing = find(repo, branch)
    if existing is not None:
        return existing
    project = main_project_dir(repo)
    root = relative_root(repo)
    _exclude(project, root)
    target = project / root / name
    # Drop records of deleted checkouts, which would otherwise block the add.
    _git(project, "worktree", "prune")
    if _ref_exists(repo, f"refs/heads/{branch}"):
        args = [str(target), branch]
    elif resume and _ref_exists(repo, f"refs/remotes/origin/{branch}"):
        args = ["--track", "-b", branch, str(target), f"origin/{branch}"]
    else:
        args = ["-b", branch, str(target), base]
    # `base` is resolved by the caller's checkout, so run the add from `repo`.
    _git_out(repo, "worktree", "add", *args)
    return target


def _holder(entry: Entry, target: Path) -> Path:
    """What to skip for one worktree: its parent only for a harness worktree
    kept under a hidden directory, else just the worktree itself — a stray
    `git worktree add src/x` must not take all of `src/` out of the scan."""
    path = entry.path.resolve()
    parent = path.parent
    harness = bool(entry.branch and entry.branch.startswith(_HARNESS_PREFIXES))
    hidden = parent.is_relative_to(target) and any(
        part.startswith(".") for part in parent.relative_to(target).parts
    )
    return parent if harness and hidden else path


def scan_exclusions(target: Path) -> list[Path]:
    """Directories a scanner of `target` must skip: the worktree root and the
    places holding git-listed worktrees, only when strictly inside `target`.

    If resolution fails nothing is excluded, so the scan still happens."""
    try:
        target = Path(target).resolve()
        entries = branch_map(target)
        candidates = {_holder(entry, target) for entry in entries[1:]}
        candidates.add(worktree_root(target).resolve())
        return sorted(path for path in candidates if _inside(path, target))
    except (OSError, RuntimeError, subprocess.SubprocessError):
        return []


def relative_exclusions(target: Path) -> list[str]:
    """`scan_exclusions` as posix paths relative to `target`, for tool flags."""
    resolved = Path(target).resolve()
    return [path.relative_to(resolved).as_posix() for path in scan_exclusions(resolved)]
