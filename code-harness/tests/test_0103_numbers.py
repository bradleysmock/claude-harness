"""Ticket 0103 FR-2/FR-3: the next number skips every number a branch or a
ticket directory holds, not only the ledger's claims."""
from __future__ import annotations

from pathlib import Path

import pytest
from claim_0103_support import cli, git, make_repo

from lib import ticket

pytestmark = pytest.mark.usefixtures("reviewed")


@pytest.mark.parametrize("held", [
    ".tickets/0007-old", ".tickets/completed/0007-old", ".tickets/abandoned/0007-old",
    ".tickets/local/0007-old", ".tickets/github/completed/0007-old",
    ".tickets/local/cancelled/0007-old",
])
def test_a_ticket_directory_holds_its_number(tmp_path: Path, held: str) -> None:
    backend = held.split("/")[1]
    project = make_repo(tmp_path / "repo", mode="local" if backend in ("local", "github") else "committed")
    (project / held).mkdir(parents=True)
    assert ticket.next_number(project) == 8


@pytest.mark.parametrize("name", ["0007", "007-x", "x0007-y", "00071-x", "\u0660\u0661\u0662\u0663-x"])
def test_only_a_leading_four_digit_number_is_held(tmp_path: Path, name: str) -> None:
    project = make_repo(tmp_path / "repo")
    (project / ".tickets" / name).mkdir()
    assert ticket.next_number(project) == 1


def test_a_local_or_remote_ticket_branch_holds_its_number(tmp_path: Path) -> None:
    project = make_repo(tmp_path / "repo")
    git(project, "branch", "ticket/0004-local")
    assert ticket.next_number(project) == 5
    git(tmp_path / "repo-origin.git", "branch", "ticket/0011-elsewhere", "main")
    assert ticket.next_number(project) == 5  # not fetched yet
    out = cli(project, "next-number")
    assert out.returncode == 0, out.stderr
    assert out.stdout.strip() == "0012"


def test_a_claim_skips_held_numbers(tmp_path: Path) -> None:
    project = make_repo(tmp_path / "repo")
    (project / ".tickets" / "local" / "completed" / "0003-done").mkdir(parents=True)
    git(tmp_path / "repo-origin.git", "branch", "ticket/0005-pushed", "main")
    assert ticket.claim(project, "widget", "Widget") == "0006-widget"


def test_a_linked_worktree_counts_the_main_checkouts_directories(tmp_path: Path) -> None:
    project = make_repo(tmp_path / "repo")
    (project / ".tickets" / "local" / "0009-there").mkdir(parents=True)
    linked = tmp_path / "linked"
    git(project, "worktree", "add", "-q", "-b", "side", str(linked))
    assert ticket.next_number(linked) == 10


def test_next_number_warns_when_the_fetch_fails(tmp_path: Path) -> None:
    project = make_repo(tmp_path / "repo")
    git(project, "remote", "set-url", "origin", str(tmp_path / "gone.git"))
    out = cli(project, "next-number")
    assert out.returncode == 0
    assert out.stdout.strip() == "0001"
    assert "could not fetch" in out.stderr
