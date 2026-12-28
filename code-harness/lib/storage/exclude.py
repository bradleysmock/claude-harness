"""Keeping `.tickets/local/` and `.tickets/github/` out of git (tickets 0089, 0090).

The entry goes in `.git/info/exclude`, not `.gitignore`: a per-clone override
must not edit tracked files. Local tickets are written only after git confirms
they are ignored and untracked."""
from __future__ import annotations

from pathlib import Path

from lib import git_exclude, gitio, worktrees
from lib.storage import layout
from lib.storage.base import StorageError


def _entry(main: Path, folder: str = layout.LOCAL) -> str:
    offset = worktrees.project_offset(main).as_posix()
    prefix = "" if offset == "." else f"{offset}/"
    return f"/{prefix}{layout.TICKETS_DIR}/{folder}/"


def add(main: Path, folder: str = layout.LOCAL) -> None:
    entry = _entry(main, folder)
    try:
        git_exclude.add(main, [entry])
    except git_exclude.GitExcludeError as exc:
        raise StorageError(f"cannot update .git/info/exclude: {exc}") from exc


def remove(main: Path) -> None:
    entry = _entry(main)
    try:
        git_exclude.remove(main, [entry])
    except git_exclude.GitExcludeError as exc:
        raise StorageError(f"cannot update .git/info/exclude: {exc}") from exc


def verify(main: Path, folder: str = layout.LOCAL) -> None:
    """Raise unless `folder`'s tickets are ignored and nothing under them is tracked."""
    probe = f"{layout.TICKETS_DIR}/{folder}/probe"
    ignored = gitio.git(main, "check-ignore", "-q", "--no-index", probe, check=False)
    if ignored.returncode != 0:
        raise StorageError(
            f"{probe} is not ignored by git: restore the entry in .git/info/exclude "
            f"(the line `{_entry(main, folder)}`) before writing tickets there"
        )
    tracked = gitio.git(
        main, "ls-files", "--", f"{layout.TICKETS_DIR}/{folder}/", check=False
    )
    if tracked.returncode != 0 or tracked.stdout.strip():
        raise StorageError(f"files under {layout.TICKETS_DIR}/{folder}/ are tracked by git")
