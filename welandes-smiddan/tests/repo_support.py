"""Shared repository builders for ticket 0098's tests: a repo whose top level holds
the project ``app/``, with ticket worktrees under ``<main>/app/.weland-worktrees/<slug>``."""
from __future__ import annotations

import subprocess
from pathlib import Path

GIT = ["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c", "commit.gpgsign=false"]


def git(repo: Path, *args: str) -> str:
    return subprocess.run([*GIT, "-C", str(repo), *args], check=True, capture_output=True,
                          text=True).stdout.strip()


def make_repo(root: Path) -> Path:
    root.mkdir(parents=True)
    subprocess.run(["git", "init", "-q", "-b", "main", str(root)], check=True)
    app = root / "app"
    (app / ".weland").mkdir(parents=True)
    (app / ".weland" / "_standards.md").write_text("trusted\n")
    (app / "mod.py").write_text("X = 1\n")
    (root / ".gitignore").write_text("app/.weland-worktrees/\n")
    git(root, "add", "-A")
    git(root, "commit", "-qm", "seed")
    return app


def worktree(app: Path, slug: str = "w", where: Path | None = None) -> Path:
    path = where if where is not None else app / ".weland-worktrees" / slug
    git(app, "worktree", "add", "-q", "-b", f"ticket/{slug}", str(path))
    return path / "app"
