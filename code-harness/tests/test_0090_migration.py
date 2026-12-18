"""Ticket 0090 — migration to and from `github`, setup, and visibility."""
from __future__ import annotations

from pathlib import Path

import pytest
from gh_support import (
    REPO,
    SECRET,
    FakeHub,
    backend,
    claim_and_publish,
    clone,
    design,
    git,
    install,
    make_github,
    make_repo,
    remote_dump,
)

from lib import gitio, ticket, ticket_cli
from lib.storage import guard, migrate
from lib.storage.base import StorageError

pytestmark = pytest.mark.usefixtures("reviewed")


@pytest.fixture
def hub(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> FakeHub:
    return install(tmp_path, monkeypatch)


def delivered_and_cancelled(project: Path) -> None:
    """0001 delivered, 0002 cancelled, in whatever mode the project is in."""
    from lib import worktrees

    slug, _ = claim_and_publish_any(project, "done-one")
    tree = worktrees.find(project, f"ticket/{slug}")
    assert tree is not None
    (tree / "code.txt").write_text("x\n", encoding="utf-8")
    git(tree, "add", "-A")
    git(tree, "commit", "-qm", "feat: code")
    ticket.deliver_squash(project, f"ticket/{slug}", slug, "Done one")
    dropped, _ = claim_and_publish_any(project, "dropped")
    ticket.cancel(project, dropped)


def claim_and_publish_any(project: Path, name: str):
    slug = ticket.claim(project, name, name.title(), push=True)
    store = backend(project)
    directory = store.ticket_dir(project, slug)
    design(directory, f"{SECRET} of {name}")
    store.publish(project, slug, f"chore(ticket): {slug[:4]} design", push=True)
    return slug, directory


def closed_files(project: Path) -> dict[tuple[str, str], dict[str, str]]:
    """(folder, slug) → name → text, newline-normalized."""
    store = backend(project)
    return {
        (t.folder, t.slug): {
            n: d.decode("utf-8").replace("\r\n", "\n")
            for n, d in t.files.items()
            if n in ("problem.md", "requirements.md", "solution.md")
        }
        for t in store.enumerate_closed(project)
    }


def apply(project: Path, to: str, **kwargs) -> migrate.Report:
    if to == "github":
        kwargs.setdefault("repo", REPO)
        kwargs.setdefault("confirm_public", True)  # the test origin is a bare path
    return migrate.migrate(project, to, apply=True, confirm=True, **kwargs)


@pytest.mark.parametrize("start, nested", [("committed", False), ("committed", True), ("local", False)])
def test_into_github_and_back_keeps_every_number_and_file(
    tmp_path: Path, hub: FakeHub, start: str, nested: bool
) -> None:
    project = make_repo(tmp_path / "repo", nested=nested)
    if start == "local":
        migrate.setup(project, "local")
        git(project, "add", ".harness.toml")
        git(project, "commit", "-qm", "local")
        git(project, "push", "-q", "origin", "main")
    delivered_and_cancelled(project)
    before = closed_files(project)
    assert len(before) == 2

    assert apply(project, "github").applied
    assert backend(project).name == "github"
    assert closed_files(project) == before
    assert len(hub.repo["issues"]) == 2
    assert {i["state"] for i in hub.repo["issues"].values()} == {"closed"}
    assert git(project, "status", "--porcelain") == ""
    assert not git(project, "ls-files", "--", ".tickets/completed")
    assert not guard.marker_is_set(gitio.ledger_read(project))

    assert apply(project, start).applied
    assert backend(project).name == start
    assert closed_files(project) == before
    assert git(project, "status", "--porcelain") == ""
    assert ticket.claim(project, "next", "Next", push=True) == "0003-next"


def test_github_to_committed_to_github_makes_new_issues(tmp_path: Path, hub: FakeHub) -> None:
    project = make_github(tmp_path / "repo")
    delivered_and_cancelled(project)
    before = closed_files(project)
    apply(project, "committed")
    assert closed_files(project) == before
    apply(project, "github")
    assert closed_files(project) == before
    assert len(hub.repo["issues"]) == 4
    assert backend(project).control_get(project, "0001", "status") == "done"


def test_github_to_local_pushes_nothing(tmp_path: Path, hub: FakeHub) -> None:
    project = make_github(tmp_path / "repo")
    delivered_and_cancelled(project)
    before = closed_files(project)
    apply(project, "local")
    assert closed_files(project) == before
    assert SECRET not in remote_dump(project)


def test_in_flight_tickets_refuse(tmp_path: Path, hub: FakeHub) -> None:
    project = make_github(tmp_path / "repo")
    claim_and_publish(project)
    with pytest.raises(StorageError, match="in flight"):
        apply(project, "committed")


@pytest.mark.parametrize("name, data, why", [
    ("solution.md", b"\xff\xfe", "UTF-8"), ("solution.md", b"a\x00", "NUL"), ("odd.bin", b"x", "odd.bin"),
])
def test_content_github_cannot_hold_is_refused_in_the_dry_run(
    tmp_path: Path, hub: FakeHub, name: str, data: bytes, why: str
) -> None:
    project = make_repo(tmp_path / "repo")
    delivered_and_cancelled(project)
    target = next((project / ".tickets" / "completed").iterdir()) / name
    target.write_bytes(data)
    git(project, "add", "-A")
    git(project, "commit", "-qm", "odd")
    git(project, "push", "-q", "origin", "main")
    report = migrate.migrate(project, "github", repo=REPO, confirm_public=True)
    assert any(why in line for line in report.lines), report.lines
    with pytest.raises(StorageError, match=why):
        apply(project, "github")
    assert target.read_bytes() == data and not hub.repo["issues"]


@pytest.mark.parametrize("match, skip", [
    ("POST issues", 0), ("POST issues", 1), ("POST comments", 1), ("PATCH issues", 1),
])
def test_an_interrupted_run_resumes(tmp_path: Path, hub: FakeHub, match: str, skip: int) -> None:
    project = make_repo(tmp_path / "repo")
    delivered_and_cancelled(project)
    before = closed_files(project)
    hub.fault(match, "lose", skip=skip)
    with pytest.raises(StorageError):
        apply(project, "github")
    assert (project / ".tickets" / "completed" / "0001-done-one" / "solution.md").is_file()
    with pytest.raises(StorageError):
        ticket.claim(project, "blocked", "Blocked", push=True)  # the marker holds
    assert apply(project, "github").applied
    assert closed_files(project) == before
    assert len(hub.repo["issues"]) == 2


def test_recovery_of_a_lost_run_leaves_the_sources(tmp_path: Path, hub: FakeHub) -> None:
    project = make_repo(tmp_path / "repo")
    delivered_and_cancelled(project)
    hub.fault("POST issues", "fail", skip=1)
    with pytest.raises(StorageError):
        apply(project, "github")
    other = clone(project, tmp_path / "other")
    assert not migrate.recover(other).applied
    assert migrate.recover(other, confirm=True).applied
    assert backend(other).name == "committed"
    assert (other / ".tickets" / "completed" / "0001-done-one" / "solution.md").is_file()
    assert apply(other, "github").applied
    assert len(closed_files(other)) == 2


def test_recovery_forward_into_local_from_github(
    tmp_path: Path, hub: FakeHub, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = make_github(tmp_path / "repo")
    delivered_and_cancelled(project)
    before = closed_files(project)
    real = migrate._append_shared

    def die_at_epoch(main, events, guard_fn):
        if events[0].get("event") == guard.EPOCH_EVENT:
            raise StorageError("lost here")
        real(main, events, guard_fn)

    monkeypatch.setattr(migrate, "_append_shared", die_at_epoch)
    with pytest.raises(StorageError, match="lost here"):
        apply(project, "local")
    monkeypatch.setattr(migrate, "_append_shared", real)
    other = clone(project, tmp_path / "other")
    assert migrate.recover(other, confirm=True).applied
    assert backend(other).name == "local"
    assert closed_files(other) == before


def test_import_local_adds_to_a_github_project(tmp_path: Path, hub: FakeHub) -> None:
    first = make_repo(tmp_path / "repo")
    other = clone(first, tmp_path / "other")
    migrate.migrate(other, "local", this_clone=True, apply=True)
    slug = ticket.claim(other, "mine", "Mine", push=False)
    design(backend(other).ticket_dir(other, slug), "from the other clone")
    ticket.cancel(other, slug, push=False)
    apply(first, "github")
    git(other, "pull", "-q", "--rebase")
    migrate.migrate(other, "github", this_clone=True, apply=True, confirm=True)
    with pytest.raises(StorageError, match="confirm-public"):
        migrate.migrate(other, "github", import_local=True, apply=True)
    assert not any("from the other clone" in i["body"] for i in hub.repo["issues"].values())
    report = migrate.migrate(other, "github", import_local=True, apply=True, confirm_public=True)
    assert report.applied
    assert any("from the other clone" in c["body"] for c in hub.comments()) or any(
        "from the other clone" in i["body"] for i in hub.repo["issues"].values()
    )


# ── FR-12: visibility ────────────────────────────────────────────────────────

@pytest.mark.parametrize("visibility", ["public", "internal"])
def test_a_repository_that_is_not_private_needs_confirmation(
    tmp_path: Path, hub: FakeHub, visibility: str
) -> None:
    hub.edit(lambda s: s["repos"][REPO].__setitem__("visibility", visibility))
    project = make_repo(tmp_path / "repo")
    with pytest.raises(StorageError, match="confirm-public"):
        migrate.setup(project, "github", repo=REPO)
    with pytest.raises(StorageError, match="confirm-public"):
        migrate.migrate(project, "github", repo=REPO, apply=True)
    assert not (project / ".harness.toml").exists()
    assert migrate.setup(project, "github", repo=REPO, confirm=True).applied


def test_unknown_visibility_or_no_issues_fails(tmp_path: Path, hub: FakeHub) -> None:
    project = make_repo(tmp_path / "repo")
    hub.edit(lambda s: s["repos"][REPO].pop("visibility"))
    with pytest.raises(StorageError, match="visibility"):
        migrate.setup(project, "github", repo=REPO, confirm=True)
    hub.edit(lambda s: s["repos"][REPO].update(visibility="private", has_issues=False))
    with pytest.raises(StorageError, match="issues"):
        migrate.setup(project, "github", repo=REPO, confirm=True)


def test_setup_warns_and_records_the_repository(
    tmp_path: Path, hub: FakeHub, capsys: pytest.CaptureFixture[str]
) -> None:
    project = make_repo(tmp_path / "repo")
    assert ticket_cli.run("setup-storage", project, ["github", "--repo", REPO]) == 1
    assert "origin" in capsys.readouterr().err  # uncheckable, so unknown
    code = ticket_cli.run("setup-storage", project, ["github", "--repo", REPO, "--confirm-public"])
    out = capsys.readouterr().out
    assert code == 0 and "history" in out and "private" in out
    assert REPO in (project / ".harness.toml").read_text(encoding="utf-8")
    assert backend(project).identity(project) == ("github.com", REPO)


def test_setup_needs_a_remote(tmp_path: Path, hub: FakeHub) -> None:
    project = make_repo(tmp_path / "repo")
    git(project, "remote", "remove", "origin")
    with pytest.raises(StorageError, match="remote"):
        migrate.setup(project, "github", repo=REPO, confirm=True)


def test_adopt_through_the_cli(
    tmp_path: Path, hub: FakeHub, capsys: pytest.CaptureFixture[str]
) -> None:
    project = make_github(tmp_path / "repo")
    slug, _ = claim_and_publish(project)
    hub.edit_issue(1, hub.issue()["body"].replace(SECRET, "edited on the web"), "writer")
    assert ticket_cli.run("adopt", project, [slug]) == 0
    out = capsys.readouterr().out
    assert "edited on the web" in out and 'trust="untrusted"' in out
    token = out.rsplit("--confirm", 1)[1].strip()
    assert ticket_cli.run("adopt", project, [slug, "--confirm", token]) == 0
    assert ticket_cli.run("sync", project, [slug]) == 0
    assert "changed: problem.md" in capsys.readouterr().out


# ── critic round 1 ───────────────────────────────────────────────────────────

def test_a_resumed_run_checks_visibility_again(tmp_path: Path, hub: FakeHub) -> None:
    project = make_repo(tmp_path / "repo")
    delivered_and_cancelled(project)
    hub.fault("POST issues", "fail", skip=1)
    with pytest.raises(StorageError):
        apply(project, "github")
    hub.edit(lambda s: s["repos"][REPO].__setitem__("visibility", "public"))
    with pytest.raises(StorageError, match="confirm-public"):
        apply(project, "github", confirm_public=False)
    assert len(hub.repo["issues"]) == 1


def test_a_close_that_never_finished_refuses_to_migrate(tmp_path: Path, hub: FakeHub) -> None:
    project = make_github(tmp_path / "repo")
    slug, _ = claim_and_publish(project)
    hub.fault("PATCH issues", "fail", times=9)
    with pytest.raises(StorageError):
        ticket.cancel(project, slug)
    hub.clear_faults()
    with pytest.raises(StorageError, match="0001.*not finished"):
        apply(project, "committed")
    ticket.cancel(project, slug)  # the named way out
    assert apply(project, "committed").applied
    assert (project / ".harness.toml").read_text(encoding="utf-8").count("committed") == 1
