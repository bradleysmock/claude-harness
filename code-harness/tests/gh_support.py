"""Shared setup for ticket 0090's tests: temp repos with a bare origin and a
fake `gh` on PATH."""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

from lib import storage, ticket
from lib.storage import migrate

REPO = "acme/tickets"
HOST = "github.com"
SECRET = "the-secret-design-sentence"


def git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), *args], capture_output=True, text=True, check=True
    ).stdout.strip()


class FakeHub:
    """The fake's state file, as tests read and edit it."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self.write({
            "host": HOST, "viewer": "lead", "next_issue": 0, "next_comment": 7_000_000_000,
            "calls": [], "faults": [],
            "repos": {REPO: {
                "private": True, "visibility": "private", "has_issues": True,
                "permissions": {"lead": "admin", "writer": "write", "reader": "read"},
                "issues": {}, "comments": {},
            }},
        })

    def read(self) -> dict:
        return json.loads(self.path.read_text(encoding="utf-8"))

    def write(self, state: dict) -> None:
        self.path.write_text(json.dumps(state), encoding="utf-8")

    def edit(self, change) -> None:
        state = self.read()
        change(state)
        self.write(state)

    @property
    def repo(self) -> dict:
        return self.read()["repos"][REPO]

    def fault(self, match: str, kind: str, *, skip: int = 0, times: int = 1) -> None:
        self.edit(lambda s: s["faults"].append(
            {"match": match, "kind": kind, "skip": skip, "times": times}
        ))

    def clear_faults(self) -> None:
        self.edit(lambda s: s.__setitem__("faults", []))

    def issue(self, number: int = 1) -> dict:
        return self.repo["issues"][str(number)]

    def comments(self, number: int = 1) -> list[dict]:
        return [c for c in self.repo["comments"].values() if c["issue"] == number]

    def add_comment(self, number: int, author: str, body: str) -> int:
        state = self.read()
        state["next_comment"] += 1
        identifier = state["next_comment"]
        state["repos"][REPO]["comments"][str(identifier)] = {
            "id": identifier, "issue": number, "body": body, "author": author,
        }
        self.write(state)
        return identifier

    def edit_comment(self, identifier: int, body: str, editor: str) -> None:
        def change(state: dict) -> None:
            comment = state["repos"][REPO]["comments"][str(identifier)]
            comment["body"], comment["editor"] = body, editor

        self.edit(change)

    def edit_issue(self, number: int, body: str, editor: str) -> None:
        def change(state: dict) -> None:
            issue = state["repos"][REPO]["issues"][str(number)]
            issue["body"], issue["editor"] = body, editor

        self.edit(change)


def install(tmp_path: Path, monkeypatch) -> FakeHub:
    """Put the fake `gh` first on PATH for this process and its children."""
    bin_dir = tmp_path / "fake-bin"
    bin_dir.mkdir()
    script = Path(__file__).with_name("fake_gh.py")
    shim = bin_dir / "gh"
    shim.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{script}" "$@"\n', encoding="utf-8")
    shim.chmod(0o755)
    hub = FakeHub(tmp_path / "hub.json")
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("FAKE_GH_STATE", str(hub.path))
    return hub


def make_repo(top: Path, *, nested: bool = False) -> Path:
    """A committed-mode repo with a bare origin; returns the project dir."""
    top.mkdir(parents=True)
    subprocess.run(["git", "init", "-q", "-b", "main", str(top)], check=True)
    git(top, "config", "user.email", "dev@x.c")
    git(top, "config", "user.name", "dev")
    project = top / "app" if nested else top
    (project / ".tickets").mkdir(parents=True)
    (project / ".tickets" / ".keep").write_text("", encoding="utf-8")
    (top / ".gitignore").write_text(".worktrees/\n.harness/\n", encoding="utf-8")
    git(top, "add", "-A")
    git(top, "commit", "-qm", "seed")
    bare = top.parent / f"{top.name}-origin.git"
    subprocess.run(["git", "init", "--bare", "-q", "-b", "main", str(bare)], check=True)
    git(top, "remote", "add", "origin", str(bare))
    git(top, "push", "-q", "-u", "origin", "main")
    return project.resolve()


def make_github(top: Path, *, nested: bool = False) -> Path:
    """A repo set up in `github` mode, its settings committed and pushed."""
    project = make_repo(top, nested=nested)
    migrate.setup(project, "github", repo=REPO, confirm=True)
    git(project, "add", ".harness.toml")
    git(project, "commit", "-qm", "chore: github tickets")
    git(project, "push", "-q", "origin", "main")
    return project


def clone(project: Path, dest: Path) -> Path:
    url = git(project, "remote", "get-url", "origin")
    subprocess.run(["git", "clone", "-q", url, str(dest)], check=True)
    git(dest, "config", "user.email", "other@x.c")
    git(dest, "config", "user.name", "other")
    return dest.resolve()


def backend(project: Path):
    return storage.get_backend(project)


def claim(project: Path, name: str = "widget") -> tuple[str, Path]:
    slug = ticket.claim(project, name, name.title(), push=True)
    directory = backend(project).ticket_dir(project, slug)
    assert directory is not None
    return slug, directory


def design(directory: Path, text: str = SECRET) -> None:
    for name in ("problem.md", "requirements.md", "solution.md"):
        (directory / name).write_text(f"# {name}\n{text}\n", encoding="utf-8")


def claim_and_publish(project: Path, name: str = "widget") -> tuple[str, Path]:
    slug, directory = claim(project, name)
    design(directory)
    assert backend(project).publish(project, slug, "design").status == "pushed"
    return slug, directory


def remote_dump(project: Path) -> str:
    """Every path and every blob on the bare origin."""
    bare = Path(git(project, "remote", "get-url", "origin"))
    out = [git(bare, "for-each-ref", "--format=%(refname)")]
    for line in git(bare, "rev-list", "--all", "--objects").splitlines():
        sha, _, path = line.partition(" ")
        out.append(path)
        if git(bare, "cat-file", "-t", sha) == "blob":
            out.append(git(bare, "cat-file", "-p", sha))
    return "\n".join(out)
