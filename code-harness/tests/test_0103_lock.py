"""Ticket 0103 FR-4: one claim lock per repository, in the git common directory,
held together with the legacy per-checkout lock during the transition."""
from __future__ import annotations

import os
import time
from pathlib import Path

import pytest
from claim_0103_support import events, git, make_repo

from lib import ticket

pytestmark = pytest.mark.usefixtures("reviewed")


def live(lock: Path) -> None:
    lock.parent.mkdir(parents=True, exist_ok=True)
    lock.write_text(f"{os.getppid()}:{int(time.time())}", encoding="utf-8")


@pytest.fixture
def quick(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ticket, "_LOCK_SLEEP_SECONDS", 0)
    monkeypatch.setattr(ticket, "_LOCK_LIVE_RETRIES", 1)


def test_every_checkout_shares_the_lock_in_the_common_dir(tmp_path: Path) -> None:
    project = make_repo(tmp_path / "repo")
    linked = tmp_path / "linked"
    git(project, "worktree", "add", "-q", "-b", "side", str(linked))
    shared = project / ".git" / "harness" / "ticket.lock"
    assert ticket._claim_locks(project) == [shared, project / ".tickets" / ".ticket.lock"]
    assert ticket._claim_locks(linked)[0] == shared


@pytest.mark.parametrize("which", ["shared", "legacy"])
def test_a_held_lock_makes_a_claim_wait_then_time_out(
        tmp_path: Path, quick: None, which: str) -> None:
    project = make_repo(tmp_path / "repo")
    shared, legacy = ticket._claim_locks(project)
    held = shared if which == "shared" else legacy
    live(held)
    with pytest.raises(RuntimeError, match=f"timed out acquiring {held}"):
        ticket.claim(project, "widget", "Widget", push_ledger=False)
    assert events(project, "claim") == []
    assert held.exists()
    other = legacy if which == "shared" else shared
    assert not other.exists()  # what was taken first is released


def test_a_claim_from_a_linked_worktree_waits_for_the_main_checkouts_claim(
        tmp_path: Path, quick: None) -> None:
    project = make_repo(tmp_path / "repo")
    linked = tmp_path / "linked"
    git(project, "worktree", "add", "-q", "-b", "side", str(linked))
    live(ticket._claim_locks(project)[0])
    with pytest.raises(RuntimeError, match="timed out acquiring"):
        ticket.claim(linked, "widget", "Widget", push_ledger=False)


def test_a_claim_releases_both_locks(tmp_path: Path) -> None:
    project = make_repo(tmp_path / "repo")
    ticket.claim(project, "widget", "Widget", push_ledger=False)
    assert [lock.exists() for lock in ticket._claim_locks(project)] == [False, False]


def test_stale_temps_are_reaped_beside_the_shared_lock(tmp_path: Path) -> None:
    project = make_repo(tmp_path / "repo")
    shared = ticket._claim_locks(project)[0]
    shared.parent.mkdir(parents=True)
    temp = shared.parent / f"{shared.name}.stale-99999999-0"
    temp.write_text("1:0", encoding="utf-8")
    old = time.time() - 3600
    os.utime(temp, (old, old))
    ticket.claim(project, "widget", "Widget", push_ledger=False)
    assert not temp.exists()


def test_a_claim_takes_the_shared_lock_first_and_releases_it_last(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    project = make_repo(tmp_path / "repo")
    shared, legacy = ticket._claim_locks(project)
    seen: list[tuple[str, Path]] = []
    acquire, release = ticket._acquire_ticket_lock, ticket._release_ticket_lock

    def acquiring(lock: Path) -> None:
        seen.append(("acquire", lock))
        acquire(lock)

    def releasing(lock: Path) -> None:
        seen.append(("release", lock))
        release(lock)

    monkeypatch.setattr(ticket, "_acquire_ticket_lock", acquiring)
    monkeypatch.setattr(ticket, "_release_ticket_lock", releasing)
    ticket.claim(project, "widget", "Widget", push_ledger=False)
    assert seen == [("acquire", shared), ("acquire", legacy),
                    ("release", legacy), ("release", shared)]
