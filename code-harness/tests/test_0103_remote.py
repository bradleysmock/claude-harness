"""Ticket 0103: only a remote named ``origin`` is a remote; another one alone
leaves the repository local."""
from __future__ import annotations

from pathlib import Path

import pytest
from claim_0103_support import cli, events, make_repo, remote_branches

from lib import gitio, ticket

pytestmark = pytest.mark.usefixtures("reviewed")


def test_an_upstream_only_remote_is_local(tmp_path: Path) -> None:
    project = make_repo(tmp_path / "repo", mode="committed", remote="upstream")
    assert not gitio.has_remote(project)
    slug = ticket.claim(project, "widget", "Widget", push=True)
    assert slug == "0001-widget"
    assert remote_branches(project, "upstream") == ["main"]
    assert [e["number"] for e in events(project, "claim")] == [1]
    out = cli(project, "next-number")
    assert out.returncode == 0 and out.stdout.strip() == "0002"
    assert out.stderr == ""


def test_origin_is_a_remote(tmp_path: Path) -> None:
    assert gitio.has_remote(make_repo(tmp_path / "repo"))
    assert not gitio.has_remote(make_repo(tmp_path / "bare-repo", remote=None))
