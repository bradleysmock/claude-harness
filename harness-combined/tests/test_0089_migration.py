"""Ticket 0089 — migrating between `committed` and `local`."""
from __future__ import annotations

import json
import subprocess
from dataclasses import replace
from pathlib import Path

import pytest
from test_0089_local_storage import git, make_repo

from lib import gitio, storage, ticket
from lib.storage import guard, migrate
from lib.storage.base import ClosedTicket, StorageConfigError, StorageRefused
from lib.storage.local import LOCAL_LEDGER

pytestmark = pytest.mark.usefixtures("reviewed")

#: Bytes a text round trip would damage.
ODD = b"line one\r\nline two\r\n\xff\xfe not utf-8\n"


def _seed(top: Path, *, nested: bool = False) -> Path:
    """A committed project with one delivered, one cancelled, one abandoned."""
    project = make_repo(top, nested=nested, mode="committed")
    delivered = ticket.claim(project, "shipped", "Shipped", push=True)
    for slug in (delivered,):
        directory = storage.get_backend(project).ticket_dir(project, slug)
        assert directory is not None
        (directory / "problem.md").write_text("problem\n", encoding="utf-8")
        for name in ("requirements.md", "solution.md"):
            (directory / name).write_text(f"{name}\n", encoding="utf-8")
        (directory / "attachment.bin").write_bytes(ODD)
        checkout = directory.parent.parent
        git(checkout, "add", "-A")
        git(checkout, "commit", "-qm", "docs")
    ticket.deliver_squash(project, f"ticket/{delivered}", delivered, "Shipped")
    for name, end in (("dropped", ticket.cancel), ("left", ticket.abandon)):
        slug = ticket.claim(project, name, name, push=True)
        end(project, slug)
    return project


def _snapshot(project: Path) -> dict[str, dict[str, bytes]]:
    return {
        f"{t.folder}/{t.slug}": t.files
        for t in storage.get_backend(project).enumerate_closed(project)
    }


def _clone(project: Path, tmp_path: Path, name: str) -> Path:
    top = tmp_path / name
    origin = git(project, "remote", "get-url", "origin")
    subprocess.run(["git", "clone", "-q", origin, str(top)], check=True)
    git(top, "config", "user.email", f"{name}@x.c")
    git(top, "config", "user.name", name)
    return top


def _numbers(records: list[dict]) -> set[tuple[str, int]]:
    return {(r["event"], r["number"]) for r in records if "number" in r}


@pytest.mark.parametrize("nested", [False, True], ids=["flat", "nested"])
def test_round_trip_is_byte_identical_and_keeps_numbers(tmp_path: Path, nested: bool) -> None:
    project = _seed(tmp_path / "repo", nested=nested)
    before = _snapshot(project)
    events = _numbers(ticket.ledger_read(project))
    assert len(before) == 3

    dry = migrate.migrate(project, "local")
    assert not dry.applied and _snapshot(project) == before
    assert any("Every clone needs" in line for line in dry.lines)

    assert migrate.migrate(project, "local", apply=True).applied
    assert storage.get_backend(project).name == "local"
    assert _snapshot(project) == before
    assert not (project / ".tickets" / "completed").exists()
    assert git(project, "status", "--porcelain", "--untracked-files=no") == ""
    shared = gitio.git(project, "ls-tree", "-r", "--name-only", "--full-tree", "origin/harness-tickets").stdout
    assert shared.split() == ["ledger.jsonl"]
    assert not guard.marker_is_set(gitio.ledger_read(project))
    assert ticket.claim(project, "after", "After") == "0004-after"
    ticket.cancel(project, "0004-after")

    with pytest.raises(migrate.MigrationError, match="NOT copied"):
        migrate.migrate(project, "committed", apply=True)
    assert migrate.migrate(project, "committed", apply=True, confirm=True).applied
    assert storage.get_backend(project).name == "committed"
    after = _snapshot(project)
    assert {k: v for k, v in after.items() if not k.endswith("0004-after")} == before
    assert "cancelled/0004-after" in after
    assert events <= _numbers(ticket.ledger_read(project))
    assert ticket.claim(project, "last", "Last", push=True) == "0005-last"


def test_refusals_leave_everything_in_place(tmp_path: Path) -> None:
    project = _seed(tmp_path / "repo")
    before = _snapshot(project)

    def refused(match: str) -> None:
        with pytest.raises(migrate.MigrationError, match=match):
            migrate.migrate(project, "local", apply=True)
        assert _snapshot(project) == before
        assert not guard.marker_is_set(gitio.ledger_read(project))

    stray = project / ".tickets" / "notes.txt"
    stray.write_text("x", encoding="utf-8")
    refused("unrecognized")
    stray.unlink()
    (project / ".gitignore").write_text("changed\n", encoding="utf-8")
    refused("uncommitted")
    git(project, "checkout", "-q", ".gitignore")
    git(project, "commit", "-q", "--allow-empty", "-m", "ahead")
    refused("differs from origin")
    git(project, "reset", "-q", "--keep", "HEAD~1")
    ticket.claim(project, "flying", "Flying", push=True)
    refused("in flight")


def test_duplicates_are_refused_then_set_aside_and_logged(tmp_path: Path) -> None:
    project = _seed(tmp_path / "repo")
    twin = project / ".tickets" / "completed" / "0001-twin"
    twin.mkdir()
    (twin / "status.md").write_text("status: done\n", encoding="utf-8")
    git(project, "add", "-A")
    git(project, "commit", "-qm", "twin")
    git(project, "push", "-q")
    with pytest.raises(migrate.MigrationError, match="duplicate"):
        migrate.migrate(project, "local", apply=True)
    report = migrate.migrate(project, "local", apply=True, leave_colliding=True)
    assert any("0001" in line and "read-only" in line for line in report.lines)
    archive = project / ".tickets" / "local" / "archive" / "completed"
    assert sorted(p.name for p in archive.iterdir()) == ["0001-shipped", "0001-twin"]
    assert (archive / "0001-shipped" / "attachment.bin").read_bytes() == ODD
    log = (project / ".harness" / "migration-log.jsonl").read_text(encoding="utf-8")
    entries = [json.loads(line) for line in log.splitlines()]
    assert {"refused-duplicate", "left-colliding"} <= {e["action"] for e in entries}
    assert git(project, "status", "--porcelain", "--untracked-files=no") == ""


def test_a_rejected_push_undoes_the_commit_and_clears_the_marker(tmp_path: Path) -> None:
    project = _seed(tmp_path / "repo")
    before, head = _snapshot(project), git(project, "rev-parse", "HEAD")
    hook = tmp_path / "repo-origin.git" / "hooks" / "pre-receive"
    hook.write_text(
        '#!/bin/sh\nwhile read old new ref; do [ "$ref" = refs/heads/main ] && exit 1; done\nexit 0\n',
        encoding="utf-8",
    )
    hook.chmod(0o755)
    with pytest.raises(migrate.MigrationError, match="undone"):
        migrate.migrate(project, "local", apply=True)
    assert git(project, "rev-parse", "HEAD") == head
    assert storage.get_backend(project).name == "committed"
    assert _snapshot(project) == before
    assert not guard.marker_is_set(gitio.ledger_read(project))
    hook.unlink()
    assert migrate.migrate(project, "local", apply=True).applied
    assert _snapshot(project) == before


@pytest.mark.parametrize(
    "step",
    ["_verify_files", "_merge_local_events", "_commit_and_push", "_remove_archives", "_append_shared"],
)
def test_an_interrupted_run_blocks_others_and_its_owner_resumes_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, step: str
) -> None:
    project = _seed(tmp_path / "repo")
    before = _snapshot(project)
    other = _clone(project, tmp_path, "other")

    def boom(*_args: object, **_kwargs: object) -> None:
        raise KeyboardInterrupt

    with monkeypatch.context() as patched:
        patched.setattr(migrate, step, boom)
        with pytest.raises(KeyboardInterrupt):
            migrate.migrate(project, "local", apply=True)
    with pytest.raises((StorageRefused, StorageConfigError)):
        ticket.claim(other, "blocked", "Blocked", push=True)
    with pytest.raises(migrate.MigrationError, match="already running"):
        git(other, "pull", "-q")
        (other / ".harness.toml").unlink(missing_ok=True)
        git(other, "checkout", "-q", ".")
        migrate.migrate(other, "local", apply=True)
    assert migrate.migrate(project, "local", apply=True).applied
    assert _snapshot(project) == before
    assert not guard.marker_is_set(gitio.ledger_read(project))


@pytest.mark.parametrize("step", ["_commit_and_push", "_remove_archives", "_append_shared"])
def test_another_clone_recovers_a_lost_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, step: str
) -> None:
    project = _seed(tmp_path / "repo")
    before = _snapshot(project)
    other = _clone(project, tmp_path, "other")

    def boom(*_args: object, **_kwargs: object) -> None:
        raise KeyboardInterrupt

    with monkeypatch.context() as patched:
        patched.setattr(migrate, step, boom)
        with pytest.raises(KeyboardInterrupt):
            migrate.migrate(project, "local", apply=True)

    forward = step != "_commit_and_push"  # its commit is already on the remote
    dry = migrate.recover(other)
    assert not dry.applied and any("lost clone held" in line for line in dry.lines)
    assert migrate.recover(other, confirm=True).applied
    assert not guard.marker_is_set(gitio.ledger_read(other))
    git(other, "pull", "-q")
    assert storage.get_backend(other).name == ("local" if forward else "committed")
    assert _snapshot(other) == before


def test_a_stale_clone_is_blocked_then_adopts_in_both_directions(tmp_path: Path) -> None:
    project = _seed(tmp_path / "repo")
    other = _clone(project, tmp_path, "other")
    migrate.migrate(project, "local", apply=True)
    with pytest.raises(StorageRefused, match="epoch"):
        ticket.claim(other, "stale", "Stale", push=True)
    git(other, "pull", "-q")
    assert storage.get_backend(other).name == "local"
    kept, _ = ticket.claim(other, "mine", "Mine"), None
    ticket.cancel(other, kept)

    migrate.migrate(project, "committed", apply=True, confirm=True)
    git(other, "pull", "-q")
    assert storage.get_backend(other).name == "committed"
    assert (other / ".tickets" / "local" / "cancelled" / kept).is_dir()  # kept

    report = migrate.migrate(other, "committed", apply=True, import_local=True)
    assert report.applied
    assert f"cancelled/{kept}" in _snapshot(other)
    assert not (other / ".tickets" / "local" / "cancelled" / kept).exists()


def test_a_mode_change_without_a_new_epoch_fails(tmp_path: Path) -> None:
    project = _seed(tmp_path / "repo")
    migrate.migrate(project, "local", apply=True)
    toml = project / ".harness.toml"
    toml.write_text(toml.read_text(encoding="utf-8").replace('"local"', '"committed"'), encoding="utf-8")
    with pytest.raises(StorageConfigError, match="without a new epoch"):
        storage.get_backend(project)


def test_this_clone_moves_only_itself(tmp_path: Path) -> None:
    project = _seed(tmp_path / "repo")
    before = _snapshot(project)
    ledger = gitio.ledger_read(project)
    head = git(project, "rev-parse", "origin/main")

    assert migrate.migrate(project, "local", this_clone=True, apply=True).applied
    assert storage.get_backend(project).name == "local"
    assert _snapshot(project) == before
    assert gitio.ledger_read(project) == ledger
    assert git(project, "rev-parse", "origin/main") == head
    assert (project / ".tickets" / "completed").is_dir()
    slug = ticket.claim(project, "private", "Private")
    assert slug == "0004-private"
    assert gitio.ledger_read(project, LOCAL_LEDGER)

    with pytest.raises(migrate.MigrationError, match="in flight"):
        migrate.migrate(project, "committed", this_clone=True, apply=True)
    ticket.cancel(project, slug)
    with pytest.raises(migrate.MigrationError, match="only in this clone"):
        migrate.migrate(project, "committed", this_clone=True, apply=True)
    assert migrate.migrate(project, "committed", this_clone=True, apply=True, confirm=True).applied
    assert storage.get_backend(project).name == "committed"
    assert gitio.ledger_read(project) == ledger
    assert (project / ".tickets" / "local" / "cancelled" / slug).is_dir()


# ── post-build critic round 1: no path may delete an unverified source ─────────

def _local_project(top: Path, *, nested: bool = False) -> tuple[Path, dict]:
    project = _seed(top, nested=nested)
    before = _snapshot(project)
    assert migrate.migrate(project, "local", apply=True).applied
    return project, before


def _interrupt_after(monkeypatch: pytest.MonkeyPatch, name: str, calls: int):
    """Let `name` run `calls` times, then die as a killed process would."""
    real = getattr(migrate, name)
    seen: list[int] = []

    def wrapper(*args: object, **kwargs: object):
        if len(seen) >= calls:
            raise KeyboardInterrupt
        seen.append(1)
        return real(*args, **kwargs)

    monkeypatch.setattr(migrate, name, wrapper)


@pytest.mark.parametrize(
    "step, calls",
    [("_write", 0), ("_publish_archives", 0), ("_commit_and_push", 0),
     ("_verify_pushed", 1), ("_append_shared", 0), ("_remove_local_sources", 0),
     ("_discard", 2)],
)
def test_an_interrupted_move_to_committed_loses_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, step: str, calls: int
) -> None:
    project, before = _local_project(tmp_path / "repo")
    with monkeypatch.context() as patched:
        _interrupt_after(patched, step, calls)
        with pytest.raises(KeyboardInterrupt):
            migrate.migrate(project, "committed", apply=True, confirm=True)
    assert migrate.migrate(project, "committed", apply=True, confirm=True).applied
    assert _snapshot(project) == before
    for rel in git(project, "ls-tree", "-r", "--name-only", "origin/main", ".tickets").split():
        assert "/." not in rel.replace(".tickets/", "").replace(".keep", "")


@pytest.mark.parametrize("to", ["local", "committed"])
def test_an_interrupt_inside_a_copy_resumes_without_a_false_duplicate(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, to: str
) -> None:
    if to == "local":
        project = _seed(tmp_path / "repo")
        before = _snapshot(project)
    else:
        project, before = _local_project(tmp_path / "repo")
    real = Path.write_bytes
    count: list[int] = []

    def dies_midway(self: Path, data: bytes) -> int:
        if ".tmp-" in str(self):
            count.append(1)
            if len(count) == 2:
                raise KeyboardInterrupt
        return real(self, data)

    with monkeypatch.context() as patched:
        patched.setattr(Path, "write_bytes", dies_midway)
        with pytest.raises(KeyboardInterrupt):
            migrate.migrate(project, to, apply=True, confirm=True)
    assert migrate.migrate(project, to, apply=True, confirm=True).applied
    assert _snapshot(project) == before


def test_a_rejected_push_to_committed_keeps_the_local_sources(tmp_path: Path) -> None:
    project, before = _local_project(tmp_path / "repo")
    head = git(project, "rev-parse", "HEAD")
    hook = tmp_path / "repo-origin.git" / "hooks" / "pre-receive"
    hook.write_text(
        '#!/bin/sh\nwhile read old new ref; do [ "$ref" = refs/heads/main ] && exit 1; done\nexit 0\n',
        encoding="utf-8",
    )
    hook.chmod(0o755)
    with pytest.raises(migrate.MigrationError, match="undone"):
        migrate.migrate(project, "committed", apply=True, confirm=True)
    assert git(project, "rev-parse", "HEAD") == head
    assert storage.get_backend(project).name == "local"
    assert _snapshot(project) == before
    assert git(project, "status", "--porcelain", "--untracked-files=all", ".tickets") == ""


@pytest.mark.parametrize("to", ["local", "committed"])
def test_rolling_back_restores_the_owner_checkout(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, to: str
) -> None:
    if to == "local":
        project = _seed(tmp_path / "repo")
        before = _snapshot(project)
    else:
        project, before = _local_project(tmp_path / "repo")
    mode_before = storage.get_backend(project).name
    with monkeypatch.context() as patched:
        patched.setattr(
            gitio, "commit", lambda *a, **k: (_ for _ in ()).throw(KeyboardInterrupt())
        )
        with pytest.raises(KeyboardInterrupt):
            migrate.migrate(project, to, apply=True, confirm=True)
    assert migrate.recover(project, confirm=True).applied
    assert storage.get_backend(project).name == mode_before
    assert _snapshot(project) == before
    assert git(project, "status", "--porcelain", "--untracked-files=all", ".tickets") == ""


def test_the_same_owner_elsewhere_cannot_resume(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = _seed(tmp_path / "repo")
    with monkeypatch.context() as patched:
        _interrupt_after(patched, "_merge_local_events", 0)
        with pytest.raises(KeyboardInterrupt):
            migrate.migrate(project, "local", apply=True)
    (project / ".harness" / "migration.json").unlink()  # a different machine
    with pytest.raises(migrate.MigrationError, match="already running"):
        migrate.migrate(project, "local", apply=True)


def _stale_local_clone(tmp_path: Path, number: str) -> tuple[Path, Path, str]:
    """A committed-again project and a second clone still holding a local ticket."""
    project, _ = _local_project(tmp_path / "repo")
    other = _clone(project, tmp_path, "other")
    storage.get_backend(other)
    slug = ticket.claim(other, "mine", "Mine")
    assert slug.startswith(number)
    ticket.cancel(other, slug)
    migrate.migrate(project, "committed", apply=True, confirm=True)
    return project, other, slug


def test_import_never_touches_a_number_another_developer_claimed(tmp_path: Path) -> None:
    project, other, slug = _stale_local_clone(tmp_path, "0004")
    theirs = ticket.claim(project, "theirs", "Theirs", push=True)
    assert theirs.startswith("0004")
    git(other, "pull", "-q")
    with pytest.raises(migrate.MigrationError, match="duplicate"):
        migrate.migrate(other, "committed", apply=True, import_local=True)
    migrate.migrate(other, "committed", apply=True, import_local=True, leave_colliding=True)
    events = gitio.ledger_read(project)
    assert gitio.fetch_ledger(project)
    events = gitio.ledger_read(project)
    assert [r["event"] for r in events if r.get("number") == 4] == ["claim"]  # still open
    assert (other / ".tickets" / "local" / "archive" / "cancelled" / slug).is_dir()


def test_an_interrupted_import_recovers_without_claiming_it_was_published(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project, other, slug = _stale_local_clone(tmp_path, "0004")
    git(other, "pull", "-q")
    with monkeypatch.context() as patched:
        _interrupt_after(patched, "_publish_archives", 0)
        with pytest.raises(KeyboardInterrupt):
            migrate.migrate(other, "committed", apply=True, import_local=True)
    with pytest.raises(migrate.MigrationError, match="already running"):
        migrate.migrate(other, "committed", apply=True, confirm=True)  # not an import
    report = migrate.recover(project)
    assert any("roll back" in line for line in report.lines)
    assert any("Do not discard" in line for line in report.lines)
    assert migrate.recover(project, confirm=True).applied
    assert (other / ".tickets" / "local" / "cancelled" / slug).is_dir()
    assert migrate.migrate(other, "committed", apply=True, import_local=True).applied
    assert f"cancelled/{slug}" in _snapshot(other)


def test_forward_recovery_tolerates_keep_files_and_refuses_a_differing_copy(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = _seed(tmp_path / "repo")
    (project / ".tickets" / "completed" / ".keep").write_text("", encoding="utf-8")
    git(project, "add", "-A")
    git(project, "commit", "-qm", "keep")
    git(project, "push", "-q")
    before = _snapshot(project)
    other = _clone(project, tmp_path, "other")
    with monkeypatch.context() as patched:
        _interrupt_after(patched, "_remove_archives", 0)
        with pytest.raises(KeyboardInterrupt):
            migrate.migrate(project, "local", apply=True)
    stale = other / ".tickets" / "local" / "completed" / "0001-shipped"
    stale.mkdir(parents=True)
    (stale / "status.md").write_text("stale\n", encoding="utf-8")
    ledger = gitio.git(other, "ls-tree", "-r", "--name-only", "origin/harness-tickets").stdout
    with pytest.raises(migrate.MigrationError, match="differs"):
        migrate.recover(other, confirm=True)
    assert gitio.git(other, "ls-tree", "-r", "--name-only", "origin/harness-tickets").stdout == ledger
    (stale / "status.md").unlink()
    stale.rmdir()
    assert migrate.recover(other, confirm=True).applied
    git(other, "pull", "-q")
    assert _snapshot(other) == before


def test_adoption_does_not_strand_in_flight_local_tickets(tmp_path: Path) -> None:
    project, _ = _local_project(tmp_path / "repo")
    other = _clone(project, tmp_path, "other")
    storage.get_backend(other)
    slug = ticket.claim(other, "flying", "Flying")
    migrate.migrate(project, "committed", apply=True, confirm=True)
    git(other, "pull", "-q")
    with pytest.raises(StorageConfigError, match="in-flight local tickets"):
        storage.get_backend(other)
    assert migrate.migrate(other, "local", this_clone=True, apply=True).applied
    assert storage.get_backend(other).name == "local"
    ticket.cancel(other, slug)
    assert migrate.migrate(other, "committed", this_clone=True, apply=True, confirm=True).applied


def test_a_hand_edit_to_local_fails_when_tickets_were_ever_claimed(tmp_path: Path) -> None:
    project = make_repo(tmp_path / "repo", mode="committed")
    ticket.claim(project, "flying", "Flying", push=True)
    (project / ".harness.toml").write_text('[tickets]\nstorage = "local"\n', encoding="utf-8")
    with pytest.raises(StorageConfigError, match="committed tickets exist"):
        storage.get_backend(project)


# ── post-build critic round 2 ────────────────────────────────────────────────

def _die_at(monkeypatch: pytest.MonkeyPatch, project: Path, step: str, to: str) -> None:
    with monkeypatch.context() as patched:
        _interrupt_after(patched, step, 0)
        with pytest.raises(KeyboardInterrupt):
            migrate.migrate(project, to, apply=True, confirm=True)


def test_resume_off_main_removes_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = _seed(tmp_path / "repo")
    _die_at(monkeypatch, project, "_commit_and_push", "local")
    archives = gitio.git(project, "ls-tree", "-r", "--name-only", "--full-tree",
                         "origin/harness-tickets").stdout
    git(project, "checkout", "-q", "-b", "feature")
    with pytest.raises(migrate.MigrationError, match="not main"):
        migrate.migrate(project, "local", apply=True)
    with pytest.raises(migrate.MigrationError, match="not main"):
        migrate.recover(project, confirm=True)
    assert gitio.git(project, "ls-tree", "-r", "--name-only", "--full-tree",
                     "origin/harness-tickets").stdout == archives


def test_resume_keeps_what_the_lead_added_since_the_interrupt(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = _seed(tmp_path / "repo")
    _die_at(monkeypatch, project, "_commit_and_push", "local")
    note = project / ".tickets" / "completed" / "backup" / "note.txt"
    note.parent.mkdir(parents=True, exist_ok=True)
    note.write_text("keep me", encoding="utf-8")
    with pytest.raises(migrate.MigrationError, match="cannot resume"):
        migrate.migrate(project, "local", apply=True)
    assert note.read_text(encoding="utf-8") == "keep me"
    note.unlink()
    note.parent.rmdir()
    (project / ".gitignore").write_text("edited\n", encoding="utf-8")
    with pytest.raises(migrate.MigrationError, match="uncommitted"):
        migrate.migrate(project, "local", apply=True)
    assert (project / ".gitignore").read_text(encoding="utf-8") == "edited\n"


def test_an_untracked_completed_directory_is_refused_and_survives(tmp_path: Path) -> None:
    project, _ = _local_project(tmp_path / "repo")
    mine = project / ".tickets" / "completed" / "0001-shipped"
    mine.mkdir(parents=True)
    (mine / "only-here.md").write_text("unique", encoding="utf-8")
    with pytest.raises(migrate.MigrationError, match="untracked"):
        migrate.migrate(project, "committed", apply=True, confirm=True)
    migrate._restore_uncommitted(project, "committed", "no-such-run")
    assert (mine / "only-here.md").read_text(encoding="utf-8") == "unique"


def test_an_archive_entry_is_never_replaced(tmp_path: Path) -> None:
    base_item = ClosedTicket("0001-x", "completed", {"status.md": b"first"})
    report = migrate.Report()
    migrate._archive_colliding(tmp_path, [base_item], report)
    migrate._archive_colliding(tmp_path, [replace(base_item, files={"status.md": b"second"})], report)
    migrate._archive_colliding(tmp_path, [base_item], report)  # already there
    archive = tmp_path / ".tickets" / "local" / "archive" / "completed"
    assert {p.name: (p / "status.md").read_bytes() for p in archive.iterdir()} == {
        "0001-x": b"first", "0001-x.2": b"second",
    }


def test_import_treats_a_same_named_claim_by_someone_else_as_a_collision(tmp_path: Path) -> None:
    project, other, slug = _stale_local_clone(tmp_path, "0004")
    theirs = ticket.claim(project, "mine", "Mine", push=True)
    assert theirs == slug
    git(other, "pull", "-q")
    with pytest.raises(migrate.MigrationError, match="duplicate"):
        migrate.migrate(other, "committed", apply=True, import_local=True)
    migrate.migrate(other, "committed", apply=True, import_local=True, leave_colliding=True)
    assert gitio.fetch_ledger(project)
    assert [r["event"] for r in gitio.ledger_read(project) if r.get("number") == 4] == ["claim"]
