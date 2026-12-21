"""Ticket 0091: the record is persisted, enforced, archived, and dropped on
reopen in `local` and `github` storage (FR-16, NFR-2; `committed` is covered in
test_0091_loop.py)."""
from __future__ import annotations

from pathlib import Path

import pytest
from gh_support import FakeHub, claim, design, install, make_github
from review_support import clean_round
from test_0089_local_storage import claim_and_design, git, make_repo

from lib import review_loop, storage, ticket, worktrees
from lib.review_loop import ReviewNotReady

#: Delivery needs a gate stamp (ticket 0099); these tests are about review.
pytestmark = pytest.mark.usefixtures("gated")

RECORD = "review-record.json"


def _code(project: Path, slug: str) -> None:
    tree = worktrees.find(project, f"ticket/{slug}")
    assert tree is not None
    (tree / "code.py").write_text("x = 1\n", encoding="utf-8")
    git(tree, "add", "code.py")
    git(tree, "commit", "-qm", "feat: code")


def _record_deliver_reopen(project: Path, slug: str, directory: Path, title: str) -> None:
    _code(project, slug)
    with pytest.raises(ReviewNotReady):
        ticket.deliver_commit(project, f"ticket/{slug}", slug, title)
    clean_round(project, slug)
    review_loop.require_ready(project, "code", slug)

    record = directory / RECORD
    text = record.read_text(encoding="utf-8")
    ticket.deliver_squash(project, f"ticket/{slug}", slug, title)
    backend = storage.get_backend(project)
    archived = backend.ticket_dir(project, slug)
    assert archived is not None and archived.parent.name == "completed"
    assert (archived / RECORD).read_text(encoding="utf-8") == text

    ticket.reopen(project, slug)
    reopened = storage.get_backend(project).ticket_dir(project, slug)
    assert reopened is not None and not (reopened / RECORD).exists()
    assert backend.read(project, slug, RECORD) is None


def test_local_record_is_archived_and_dropped_on_reopen(tmp_path: Path) -> None:
    project = make_repo(tmp_path / "repo")
    slug, directory = claim_and_design(project)
    _record_deliver_reopen(project, slug, directory, "Widget")
    assert git(project, "log", "--all", "--name-only", "--format=").count(RECORD) == 0


@pytest.fixture
def hub(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> FakeHub:
    return install(tmp_path, monkeypatch)


def test_github_record_is_uploaded_and_dropped_on_reopen(tmp_path: Path, hub: FakeHub) -> None:
    from lib.storage import records

    project = make_github(tmp_path / "repo")
    slug, directory = claim(project)
    design(directory)
    storage.get_backend(project).publish(project, slug, "design")
    clean_round(project, slug)
    stored = records.read(project, slug)
    assert stored is not None
    assert stored["files"][RECORD] == (directory / RECORD).read_text(encoding="utf-8")

    edited = (directory / RECORD).read_text(encoding="utf-8") + "\n"
    (directory / RECORD).write_text(edited, encoding="utf-8")
    with pytest.raises(ReviewNotReady, match="persisted"):
        review_loop.require_ready(project, "code", slug)
    (directory / RECORD).write_text(stored["files"][RECORD], encoding="utf-8")
    _record_deliver_reopen(project, slug, directory, "Widget")


def test_github_save_refuses_to_overwrite_another_clones_record(
    tmp_path: Path, hub: FakeHub
) -> None:
    from lib.storage import records
    from lib.storage.base import StorageError

    project = make_github(tmp_path / "repo")
    slug, directory = claim(project)
    design(directory)
    storage.get_backend(project).publish(project, slug, "design")
    clean_round(project, slug)
    mine = (directory / RECORD).read_text(encoding="utf-8")

    def elsewhere(current: dict | None) -> dict:
        assert current is not None
        current["files"][RECORD] = mine + "\n"
        return current

    records.update(project, slug, elsewhere)
    with pytest.raises(StorageError, match="sync"):
        review_loop.Loop(project, slug, "code").polish()
    assert (directory / RECORD).read_text(encoding="utf-8") == mine
    stored = records.read(project, slug)
    assert stored is not None and stored["files"][RECORD] == mine + "\n"
