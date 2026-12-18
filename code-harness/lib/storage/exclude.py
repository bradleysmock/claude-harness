"""Keeping `.tickets/local/` and `.tickets/github/` out of git (tickets 0089, 0090).

The entry goes in `.git/info/exclude`, not `.gitignore`: a per-clone override
must not edit tracked files. Local tickets are written only after git confirms
they are ignored and untracked."""
from __future__ import annotations

from pathlib import Path

from lib import gitio, worktrees
from lib.storage import layout
from lib.storage.base import StorageError


def _entry(main: Path, folder: str = layout.LOCAL) -> str:
    offset = worktrees.project_offset(main).as_posix()
    prefix = "" if offset == "." else f"{offset}/"
    return f"/{prefix}{layout.TICKETS_DIR}/{folder}/"


def _exclude_file(main: Path) -> Path:
    common = gitio.git(main, "rev-parse", "--git-common-dir").stdout.strip()
    return (main / common).resolve() / "info" / "exclude"


def add(main: Path, folder: str = layout.LOCAL) -> None:
    path = _exclude_file(main)
    entry = _entry(main, folder)
    text = path.read_text(encoding="utf-8") if path.exists() else ""
    if entry in text.splitlines():
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    separator = "" if not text or text.endswith("\n") else "\n"
    path.write_text(f"{text}{separator}{entry}\n", encoding="utf-8")


def remove(main: Path) -> None:
    path = _exclude_file(main)
    if not path.exists():
        return
    entry = _entry(main)
    lines = path.read_text(encoding="utf-8").splitlines()
    path.write_text("".join(f"{ln}\n" for ln in lines if ln != entry), encoding="utf-8")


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
