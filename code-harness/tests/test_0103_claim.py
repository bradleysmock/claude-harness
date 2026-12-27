"""Ticket 0103 FR-1: a claim pushes the ledger by default and the ticket
branch only when asked."""
from __future__ import annotations

from pathlib import Path

import pytest
from claim_0103_support import cli, events, make_repo, remote_branches

from lib import ticket

pytestmark = pytest.mark.usefixtures("reviewed")


@pytest.mark.parametrize(("kwargs", "ledger", "branch"), [
    ({}, True, False),
    ({"push_branch": True}, True, True),
    ({"push_ledger": False}, False, False),
    ({"push": True}, True, True),
    ({"push": False}, False, False),
])
def test_what_a_claim_pushes(tmp_path: Path, kwargs: dict, ledger: bool, branch: bool) -> None:
    project = make_repo(tmp_path / "repo", mode="committed")
    slug = ticket.claim(project, "widget", "Widget", **kwargs)
    pushed = remote_branches(project)
    assert ("harness-tickets" in pushed) is ledger
    assert (f"ticket/{slug}" in pushed) is branch


@pytest.mark.parametrize(("flags", "branch"), [
    ([], False), (["--push"], True), (["--push-branch"], True), (["--no-push-branch"], False),
])
def test_the_cli_flags(tmp_path: Path, flags: list[str], branch: bool) -> None:
    project = make_repo(tmp_path / "repo", mode="committed")
    out = cli(project, "claim", "widget", "Widget", *flags)
    assert out.returncode == 0, out.stderr
    assert out.stdout.strip() == "0001-widget"
    pushed = remote_branches(project)
    assert "harness-tickets" in pushed
    assert ("ticket/0001-widget" in pushed) is branch


def test_no_push_ledger_keeps_the_claim_local(tmp_path: Path) -> None:
    project = make_repo(tmp_path / "repo")
    out = cli(project, "claim", "widget", "Widget", "--no-push-ledger")
    assert out.returncode == 0, out.stderr
    assert "harness-tickets" not in remote_branches(project)
    assert [e["number"] for e in events(project, "claim")] == [1]


@pytest.mark.parametrize("flags", [
    ["--push-ledger", "--no-push-ledger"], ["--push-branch", "--no-push-branch"], ["--bogus"],
    ["--push", "--no-push-ledger"], ["--push", "--no-push-branch"],
])
def test_bad_flags_are_a_usage_error(tmp_path: Path, flags: list[str]) -> None:
    project = make_repo(tmp_path / "repo")
    out = cli(project, "claim", "widget", "Widget", *flags)
    assert out.returncode == 2
    assert "usage" in out.stderr
    assert events(project, "claim") == []


def test_the_docs_match_the_claim() -> None:
    root = Path(__file__).resolve().parent.parent
    problem = (root / "commands" / "problem.md").read_text(encoding="utf-8")
    assert 'ticket.py" claim <slug> "<title>"`' in problem
    assert "harness/ticket.lock" in problem
    for name in ("cancel.md", "abandon.md"):
        assert "rm -f .tickets/.ticket.lock" not in (root / "commands" / name).read_text(encoding="utf-8")
    reference = (root / "context" / "harness-reference.md").read_text(encoding="utf-8")
    assert "ticket/NNNN-*" in reference and "--push-branch" in reference
