"""Materialise a stripped harness revision (FR-3).

Only the configured plugin directories are exported, straight from git, so the
working tree's uncommitted state, the eval corpus and every other part of the
repository never reach the agent. Tickets, tests and docs are then removed so
the agent cannot read answers or tune itself to the harness's own test suite.
"""

from __future__ import annotations

import fnmatch
import io
import shutil
import subprocess
import tarfile
from pathlib import Path

from .model import PluginSet


class RevisionError(RuntimeError):
    pass


def resolve_commit(repo: Path, git_rev: str) -> str:
    proc = subprocess.run(
        ["git", "rev-parse", "--verify", f"{git_rev}^{{commit}}"],
        cwd=repo,
        capture_output=True,
        text=True,
    )
    if proc.returncode != 0:
        raise RevisionError(f"unknown git revision {git_rev!r}: {proc.stderr.strip()}")
    return proc.stdout.strip()


def export_revision(repo: Path, git_rev: str, plugin_set: PluginSet, dest: Path) -> list[str]:
    """Write the stripped plugin trees to `dest/<plugin>/`; return the inventory."""
    commit = resolve_commit(repo, git_rev)
    archive = subprocess.run(
        ["git", "archive", "--format=tar", commit, "--", *plugin_set.plugins],
        cwd=repo,
        capture_output=True,
    )
    if archive.returncode != 0:
        raise RevisionError(archive.stderr.decode(errors="replace").strip())
    dest.mkdir(parents=True, exist_ok=False)
    with tarfile.open(fileobj=io.BytesIO(archive.stdout)) as tar:
        tar.extractall(dest, filter="data")
    for plugin in plugin_set.plugins:
        if not (dest / plugin).is_dir():
            raise RevisionError(f"plugin directory {plugin!r} absent at {git_rev}")
    strip(dest, plugin_set.strip_dirs, plugin_set.strip_files)
    return inventory(dest)


def strip(root: Path, dir_names: tuple[str, ...], file_patterns: tuple[str, ...]) -> None:
    # Walk top-down and prune, so a removed directory is never descended into.
    for path in sorted(root.rglob("*"), key=lambda p: len(p.parts)):
        if not path.exists() and not path.is_symlink():
            continue
        if path.is_dir() and not path.is_symlink() and path.name in dir_names:
            shutil.rmtree(path)
        elif path.is_file() and any(fnmatch.fnmatch(path.name, pat) for pat in file_patterns):
            path.unlink()


def inventory(root: Path) -> list[str]:
    return sorted(p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file())
