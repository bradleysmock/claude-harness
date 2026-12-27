"""Shared repositories for the ticket 0103 claim tests."""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from lib import ticket

PLUGIN = Path(__file__).resolve().parent.parent


def git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True,
                          check=True).stdout.strip()


def make_repo(top: Path, *, mode: str = "local", remote: str | None = "origin") -> Path:
    """A repo in ``mode`` with one commit and, unless ``remote`` is None, a bare
    remote of that name; returns the project dir."""
    top.mkdir(parents=True)
    subprocess.run(["git", "init", "-q", "-b", "main", str(top)], check=True)
    git(top, "config", "user.email", "dev@x.c")
    git(top, "config", "user.name", "dev")
    (top / ".tickets").mkdir()
    (top / ".tickets" / ".keep").write_text("", encoding="utf-8")
    (top / ".gitignore").write_text(".worktrees/\n.harness/\n", encoding="utf-8")
    if mode != "committed":
        (top / ".harness.toml").write_text(f'[tickets]\nstorage = "{mode}"\n', encoding="utf-8")
    git(top, "add", "-A")
    git(top, "commit", "-qm", "seed")
    if remote is not None:
        bare = top.parent / f"{top.name}-{remote}.git"
        subprocess.run(["git", "init", "--bare", "-q", "-b", "main", str(bare)], check=True)
        git(top, "remote", "add", remote, str(bare))
        git(top, "push", "-q", "-u", remote, "main")
    return top.resolve()


def events(project: Path, kind: str) -> list[dict]:
    return [r for r in ticket.ledger_read(project) if r.get("event") == kind]


def remote_branches(project: Path, remote: str = "origin") -> list[str]:
    out = git(project, "ls-remote", "--heads", remote)
    return [line.split("refs/heads/", 1)[1] for line in out.splitlines()]


def cli(project: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run([sys.executable, str(PLUGIN / "lib" / "ticket.py"), *args],
                          cwd=project, capture_output=True, text=True, timeout=120)
