"""Ticket 0103 FR-5: a claim that fails after its number is recorded leaves
nothing in progress and records the number as abandoned."""
from __future__ import annotations

from pathlib import Path

import pytest
from claim_0103_support import cli, events, git, make_repo, remote_branches
from gh_support import install, make_github

from lib import storage, ticket, worktrees

pytestmark = pytest.mark.usefixtures("reviewed")


def fail_after(monkeypatch: pytest.MonkeyPatch, project: Path, exc: BaseException) -> None:
    """Make the backend's materialize_claim do its work, then raise ``exc``."""
    backend_type = type(storage.get_backend(project))
    real = backend_type.materialize_claim

    def materialize(self, project: Path, slug: str, stub: str, *, push: bool) -> None:
        real(self, project, slug, stub, push=push)
        raise exc

    monkeypatch.setattr(backend_type, "materialize_claim", materialize)


def assert_undone(project: Path) -> None:
    assert worktrees.find(project, "ticket/0001-widget") is None
    assert git(project, "branch", "--list", "ticket/0001-widget") == ""
    (abandoned,) = events(project, "abandoned")
    assert abandoned["number"] == 1 and abandoned["slug"] == "widget"
    assert abandoned["reason"].startswith("claim failed: ")


@pytest.mark.parametrize("mode", ["local", "committed"])
def test_a_failed_claim_is_undone(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mode: str) -> None:
    project = make_repo(tmp_path / "repo", mode=mode)
    fail_after(monkeypatch, project, RuntimeError("boom"))
    with pytest.raises(ticket.ClaimFailed, match="0001-widget failed .*boom.*0001 is abandoned"):
        ticket.claim(project, "widget", "Widget")
    assert_undone(project)
    if mode == "local":
        root = project / ".tickets" / "local"
        assert not (root / "0001-widget").exists()
        status = (root / "abandoned" / "0001-widget" / "status.md").read_text()
        assert "status: abandoned" in status
    assert ticket.next_number(project) == 2


def test_a_failed_github_claim_closes_its_issue(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    hub = install(tmp_path, monkeypatch)
    project = make_github(tmp_path / "repo")
    fail_after(monkeypatch, project, RuntimeError("boom"))
    with pytest.raises(ticket.ClaimFailed):
        ticket.claim(project, "widget", "Widget")
    assert_undone(project)
    issue = hub.issue()
    assert issue["state"] == "closed" and issue["state_reason"] == "not_planned"
    from lib.storage import records
    record = records.read(project, "0001-widget")
    assert record is not None and record["closed"] == "abandoned"


def test_a_lost_issue_create_is_found_and_closed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    hub = install(tmp_path, monkeypatch)
    project = make_github(tmp_path / "repo")
    hub.fault("POST issues", "lose")
    with pytest.raises(ticket.ClaimFailed):
        ticket.claim(project, "widget", "Widget")
    assert_undone(project)
    assert hub.issue()["state"] == "closed"


def test_an_interrupt_is_undone_and_re_raised(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    project = make_repo(tmp_path / "repo")
    fail_after(monkeypatch, project, KeyboardInterrupt())
    with pytest.raises(KeyboardInterrupt):
        ticket.claim(project, "widget", "Widget")
    assert_undone(project)


def test_a_failed_abandon_record_is_reported(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    project = make_repo(tmp_path / "repo")
    fail_after(monkeypatch, project, RuntimeError("boom"))

    def no_ledger(*args, **kwargs):
        raise RuntimeError("ledger down")

    monkeypatch.setattr(ticket, "_append_lifecycle", no_ledger)
    with pytest.raises(ticket.ClaimFailed,
                       match=r"recording number 0001 as abandoned: ledger down.*abandon 0001"):
        ticket.claim(project, "widget", "Widget")


def test_the_cli_exits_1_on_a_failed_claim(tmp_path: Path) -> None:
    project = make_repo(tmp_path / "repo")
    blocker = project / worktrees.relative_root(project) / "0001-widget"
    blocker.mkdir(parents=True)
    (blocker / "in-the-way").write_text("x", encoding="utf-8")
    out = cli(project, "claim", "widget", "Widget")
    assert out.returncode == 1, (out.stdout, out.stderr)
    assert "0001 is abandoned" in out.stderr
    assert [e["number"] for e in events(project, "abandoned")] == [1]


def test_a_pushed_branch_is_deleted_from_origin_on_undo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    project = make_repo(tmp_path / "repo", mode="committed")
    real = ticket._create_branch_and_worktree

    def then_fail(*args, **kwargs):
        real(*args, **kwargs)
        raise RuntimeError("boom")

    monkeypatch.setattr(ticket, "_create_branch_and_worktree", then_fail)
    with pytest.raises(ticket.ClaimFailed):
        ticket.claim(project, "widget", "Widget", push_branch=True)
    assert "ticket/0001-widget" not in remote_branches(project)
    assert_undone(project)


def test_a_lost_heartbeat_after_the_append_undoes_the_claim(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    project = make_repo(tmp_path / "repo")
    beats = iter([True, True, False, False])  # build's beats pass, the one before materialize fails
    monkeypatch.setattr(ticket, "_heartbeat_ticket_lock", lambda lock: next(beats))
    with pytest.raises(ticket.ClaimFailed, match="lock ownership"):
        ticket.claim(project, "widget", "Widget")
    assert_undone(project)


def test_a_claim_recorded_before_the_append_raised_is_undone(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    project = make_repo(tmp_path / "repo")
    real = ticket.ledger_append

    def recorded_then_timed_out(*args, **kwargs):
        real(*args, **kwargs)
        raise RuntimeError("ledger_txn: git push timed out after 60s")

    monkeypatch.setattr(ticket, "ledger_append", recorded_then_timed_out)
    with pytest.raises(ticket.ClaimFailed, match="timed out"):
        ticket.claim(project, "widget", "Widget")
    assert_undone(project)


def test_a_claim_never_recorded_is_not_undone(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    project = make_repo(tmp_path / "repo")

    def rejected(*args, **kwargs):
        raise RuntimeError("ledger_txn exhausted 5 retries")

    monkeypatch.setattr(ticket, "ledger_append", rejected)
    with pytest.raises(RuntimeError, match="exhausted"):
        ticket.claim(project, "widget", "Widget")
    assert events(project, "abandoned") == []


def test_an_interrupt_during_the_undo_finishes_the_undo(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    project = make_repo(tmp_path / "repo")
    fail_after(monkeypatch, project, RuntimeError("boom"))
    backend_type = type(storage.get_backend(project))

    def interrupted(self, project: Path, slug: str) -> None:
        raise KeyboardInterrupt

    monkeypatch.setattr(backend_type, "discard_claim", interrupted)
    with pytest.raises(KeyboardInterrupt):
        ticket.claim(project, "widget", "Widget")
    assert worktrees.find(project, "ticket/0001-widget") is None
    assert [e["number"] for e in events(project, "abandoned")] == [1]
    assert "ticket.py abandon 0001" in capsys.readouterr().err


def test_a_lost_lock_still_releases_the_locks_it_owns(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    project = make_repo(tmp_path / "repo")
    monkeypatch.setattr(ticket, "_heartbeat_ticket_lock", lambda lock: False)
    with pytest.raises(ticket._LockOwnershipLost):
        ticket.claim(project, "widget", "Widget")
    assert [lock.exists() for lock in ticket._claim_locks(project)] == [False, False]


def test_a_nested_project_counts_its_own_ticket_directories(tmp_path: Path) -> None:
    top = tmp_path / "mono"
    top.mkdir()
    git(top, "init", "-q", "-b", "main")
    git(top, "config", "user.email", "dev@x.c")
    git(top, "config", "user.name", "dev")
    app = top / "app"
    (app / ".tickets" / "local" / "0006-held").mkdir(parents=True)
    (app / ".harness.toml").write_text('[tickets]\nstorage = "local"\n')
    (top / ".gitignore").write_text(".worktrees/\n.harness/\napp/.tickets/local/\n")
    git(top, "add", "-A")
    git(top, "commit", "-qm", "seed")
    assert ticket.next_number(app) == 7


def test_an_unreadable_ledger_after_the_append_raised_names_the_number(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    project = make_repo(tmp_path / "repo")
    real = ticket.ledger_append

    def recorded_then_timed_out(*args, **kwargs):
        real(*args, **kwargs)
        raise RuntimeError("ledger_txn: git push timed out after 60s")

    monkeypatch.setattr(ticket, "ledger_append", recorded_then_timed_out)
    backend_type = type(storage.get_backend(project))
    monkeypatch.setattr(backend_type, "ledger_fetch", lambda self, project: False)
    with pytest.raises(ticket.ClaimFailed, match=r"could not be re-read.*abandon 0001"):
        ticket.claim(project, "widget", "Widget")
