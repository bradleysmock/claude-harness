"""Ticket 0109: a claim takes only the repository-wide lock, and refuses when
the git common directory cannot be resolved."""
from __future__ import annotations

from pathlib import Path

import pytest
from claim_0103_support import make_repo
from test_0089_migration import _seed

from lib import gate_stamp, settings, ticket
from lib.storage import migrate

ROOT = Path(__file__).resolve().parent.parent
pytestmark = pytest.mark.usefixtures("reviewed")


def test_a_claim_holds_only_the_shared_lock(tmp_path: Path) -> None:
    project = make_repo(tmp_path / "repo")
    assert ticket._claim_locks(project) == [project / ".git" / "harness" / "ticket.lock"]


def _no_common_dir(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(gate_stamp, "common_dir", lambda _repo: None)


def test_no_common_dir_refuses_instead_of_falling_back(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    project = make_repo(tmp_path / "repo")
    _no_common_dir(monkeypatch)
    with pytest.raises(RuntimeError, match="cannot resolve the git common directory"):
        ticket._claim_locks(project)


def test_a_claim_refuses_before_writing_the_ledger(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    project = make_repo(tmp_path / "repo")
    _no_common_dir(monkeypatch)

    def reached(*_a: object, **_k: object) -> None:
        raise AssertionError("ledger_append must not be reached")
    monkeypatch.setattr(ticket, "ledger_append", reached)
    with pytest.raises(RuntimeError, match="cannot resolve the git common directory"):
        ticket.claim(project, "widget", "Widget", push_ledger=False)
    assert not (project / ".tickets" / ".ticket.lock").exists()


def test_this_clone_migration_refuses_before_writing(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    project = _seed(tmp_path / "repo")
    _no_common_dir(monkeypatch)
    with pytest.raises(RuntimeError, match="cannot resolve the git common directory"):
        migrate.migrate(project, "local", this_clone=True, apply=True)
    assert not (project / settings.LOCAL_SETTINGS_FILE).exists()


def test_a_leftover_legacy_lock_does_not_block_a_claim(tmp_path: Path) -> None:
    project = make_repo(tmp_path / "repo")
    (project / ".tickets" / ".ticket.lock").write_text("1:1", encoding="utf-8")
    assert ticket.claim(project, "widget", "Widget", push_ledger=False) == "0001-widget"
    assert (project / ".tickets" / ".ticket.lock").read_text(encoding="utf-8") == "1:1"


def test_leftover_legacy_files_still_migrate_and_pass_the_guard(tmp_path: Path) -> None:
    tickets = tmp_path / ".tickets"
    tickets.mkdir()
    (tickets / ".ticket.lock").write_text("1:1", encoding="utf-8")
    (tickets / ".ticket.lock.stale-1").write_text("1:1", encoding="utf-8")
    assert migrate._unrecognized(tmp_path) == []
    guard = (ROOT / "hooks" / "ticket_commit_guard.py").read_text(encoding="utf-8")
    assert '".tickets/.ticket.lock"' in guard and '".tickets/.ticket.lock.stale-"' in guard


def test_docs_describe_one_lock() -> None:
    reference = (ROOT / "context" / "harness-reference.md").read_text(encoding="utf-8")
    assert "harness/ticket.lock" in reference
    assert "still taken during the transition" not in reference
    init = (ROOT / "commands" / "init.md").read_text(encoding="utf-8")
    assert ".tickets/.ticket.lock" in init and "before 1.14.0" in init
    problem = (ROOT / "commands" / "problem.md").read_text(encoding="utf-8")
    assert "during the transition, the legacy `.tickets/.ticket.lock`" not in problem
    assert "releases it on every exit path" in problem


def test_code_comments_describe_one_lock() -> None:
    ticket_src = (ROOT / "lib" / "ticket.py").read_text(encoding="utf-8")
    migrate_src = (ROOT / "lib" / "storage" / "migrate.py").read_text(encoding="utf-8")
    for stale in ("local same-machine claim lock (.tickets/.ticket.lock)",
                  "unchanged from the prior hand-run Bash protocol",
                  "plus the legacy per-checkout one",
                  "def _lock_path("):
        assert stale not in ticket_src, stale
    assert "Holds the local lock" not in migrate_src
    assert "Holds the repository-wide claim lock" in migrate_src
