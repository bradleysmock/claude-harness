"""Ticket 0093, FR-12: every squash path refuses to merge a changed frozen net."""
from __future__ import annotations

import subprocess
from pathlib import Path

import pytest
from test_0093_frozen_net import (
    NET,
    anchor_env,  # noqa: F401 - autouse fixture: restores the anchor
    freeze,
    git,
    make_repo,
    write_manifest,
)

from gates import frozen_net as fn
from lib import storage, ticket
from lib.storage import digest

pytestmark = pytest.mark.usefixtures("reviewed")


def branch(app: Path, name: str = "ticket/x") -> Path:
    """Check out a branch in a linked worktree; returns its ``app`` directory."""
    path = app / ".worktrees" / name.replace("/", "-")
    git(app, "worktree", "add", "-q", "-b", name, str(path))
    return path / "app"


def commit(wt: Path, message: str = "change") -> None:
    git(wt, "add", "-A")
    git(wt, "commit", "-qm", message)


def tip(app: Path, name: str = "ticket/x") -> str:
    return git(app, "rev-parse", f"refs/heads/{name}")


def refusal(app: Path, name: str = "ticket/x") -> list[str]:
    return sorted({e.code or "" for e in fn.check_delivery(app, tip(app, name))})


@pytest.fixture
def app(tmp_path: Path) -> Path:
    return make_repo(tmp_path / "repo")


# --------------------------------------------------------------------------- check_delivery


def test_clean_branch_delivers(app: Path) -> None:
    freeze(app)
    wt = branch(app)
    (wt / "mod.py").write_text("X = 2\n")
    commit(wt)
    assert refusal(app) == []


def test_no_manifest_anywhere_delivers(app: Path) -> None:
    wt = branch(app)
    (wt / NET).write_text("free to change\n")
    commit(wt)
    assert refusal(app) == []


@pytest.mark.parametrize("change", ["edit", "delete", "rename"])
def test_branch_changes_a_net_file(app: Path, change: str) -> None:
    freeze(app)
    wt = branch(app)
    if change == "edit":
        (wt / NET).write_text("edited\n")
    elif change == "delete":
        (wt / NET).unlink()
    else:
        git(wt, "mv", NET, "tests/test_moved.py")
    commit(wt)
    assert refusal(app) == [fn.CHANGED]


def test_branch_edits_the_manifest(app: Path) -> None:
    freeze(app)
    wt = branch(app)
    manifest = wt / ".test-harness" / "frozen-net.txt"
    manifest.write_text(manifest.read_text() + "# edited\n")
    commit(wt)
    assert refusal(app) == [fn.MANIFEST_CHANGED]


def test_net_frozen_on_main_after_the_branch_point_is_enforced(app: Path) -> None:
    wt = branch(app)
    (wt / NET).write_text("branch edit\n")
    commit(wt)
    freeze(app)  # main now freezes the file the branch changes
    assert refusal(app) == [fn.CHANGED]


def test_non_ascii_net_file_name(app: Path) -> None:
    name = "tests/test_naïve.py"
    (app / name).write_text("def test_x():\n    assert 1\n")
    write_manifest(app, [app / name])
    git(app, "add", "-A")
    git(app, "commit", "-qm", "freeze")
    wt = branch(app)
    (wt / name).write_text("edited\n")
    commit(wt)
    assert refusal(app) == [fn.CHANGED]


@pytest.mark.parametrize("body", ["garbage\n", "/etc/hosts\t" + "0" * 64 + "\n"])
def test_bad_manifest_at_the_target_refuses_with_tool_error(app: Path, body: str) -> None:
    (app / ".test-harness").mkdir()
    (app / ".test-harness" / "frozen-net.txt").write_text(body)
    git(app, "add", "-A")
    git(app, "commit", "-qm", "bad manifest")
    wt = branch(app)
    (wt / "mod.py").write_text("X = 3\n")
    commit(wt)
    assert refusal(app) == [fn.TOOL_ERROR]


def test_git_failure_refuses_with_tool_error(app: Path) -> None:
    assert [e.code for e in fn.check_delivery(app, "0" * 40)] == [fn.TOOL_ERROR]


# --------------------------------------------------------------------------- squash verbs


def _project(tmp_path: Path) -> Path:
    """A ticket project (code-harness layout) at the repo's top level, with a frozen net."""
    top = tmp_path / "proj"
    top.mkdir()
    subprocess.run(["git", "init", "-q", "-b", "main", str(top)], check=True)
    git(top, "config", "user.email", "dev@x.c")
    git(top, "config", "user.name", "dev")
    (top / ".tickets").mkdir()
    (top / ".tickets" / ".keep").write_text("")
    (top / ".gitignore").write_text(".worktrees/\n.harness/\n")
    (top / "tests").mkdir()
    (top / NET).write_text("def test_char():\n    assert 1\n")
    write_manifest(top, [top / NET])
    git(top, "add", "-A")
    git(top, "commit", "-qm", "seed")
    return top


def _claimed(project: Path, name: str) -> tuple[str, Path]:
    slug = ticket.claim(project, name, name.title())
    directory = storage.get_backend(project).ticket_dir(project, slug)
    assert directory is not None
    for doc in digest.DOCUMENTS:
        (directory / doc).write_text(f"# {doc}\n")
    worktree = directory.parent.parent
    return slug, worktree


def test_deliver_commit_refuses_and_leaves_main_unchanged(tmp_path: Path) -> None:
    project = _project(tmp_path)
    slug, wt = _claimed(project, "widget")
    (wt / NET).write_text("edited\n")
    commit(wt, "edit net")
    before = git(project, "rev-parse", "HEAD")
    with pytest.raises(RuntimeError, match=fn.CHANGED):
        ticket.deliver_commit(project, f"ticket/{slug}", slug, "Widget")
    assert git(project, "rev-parse", "HEAD") == before
    assert git(project, "status", "--porcelain") == ""


def test_deliver_commit_squashes_the_branch_not_a_same_named_tag(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    project = _project(tmp_path)
    slug, wt = _claimed(project, "widget")
    (wt / "feature.py").write_text("OK = 1\n")
    commit(wt, "feature")
    # A tag named like the branch points at a commit that edits the net.
    (wt / NET).write_text("edited\n")
    commit(wt, "bad")
    git(project, "tag", f"ticket/{slug}", f"refs/heads/ticket/{slug}")
    git(wt, "reset", "-q", "--hard", "HEAD~1")
    assert ticket._branch_tip(project, f"ticket/{slug}") == git(project, "rev-parse", f"refs/heads/ticket/{slug}")
    # The review record resolves names its own way; this test is about the squash.
    monkeypatch.setattr(ticket.review_loop, "require_ready", lambda *a, **k: None)
    ticket.deliver_commit(project, f"ticket/{slug}", slug, "Widget")
    assert (project / "feature.py").read_text() == "OK = 1\n"
    assert (project / NET).read_text() == "def test_char():\n    assert 1\n"


def test_deliver_batch_refuses_a_changed_net(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    project = _project(tmp_path)
    git(project, "branch", "batch/b")
    wt = project / ".worktrees" / "batch-b"
    git(project, "worktree", "add", "-q", str(wt), "batch/b")
    (wt / NET).write_text("edited\n")
    commit(wt, "edit net")
    head = git(project, "rev-parse", "refs/heads/batch/b")
    monkeypatch.setattr(ticket, "_check_batch", lambda repo, b, members, tip_sha: [".tickets/0001-x"])
    before = git(project, "rev-parse", "HEAD")
    with pytest.raises(RuntimeError, match=fn.CHANGED):
        ticket.deliver_squash_batch(project, "batch/b", [{"slug": "0001-x", "title": "X", "head": head}])
    assert git(project, "rev-parse", "HEAD") == before


def test_deliver_batch_checks_the_branch_not_a_same_named_tag(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    project = _project(tmp_path)
    git(project, "branch", "batch/b")
    git(project, "tag", "batch/b", "HEAD")
    wt = project / ".worktrees" / "batch-b"
    git(project, "worktree", "add", "-q", str(wt), "batch/b")
    (wt / NET).write_text("edited\n")
    commit(wt, "edit net")
    seen: list[str] = []

    def check(repo: Path, b: str, members: list[dict[str, str]], tip_sha: str) -> list[str]:
        seen.append(tip_sha)
        return [".tickets/0001-x"]

    monkeypatch.setattr(ticket, "_check_batch", check)
    with pytest.raises(RuntimeError, match=fn.CHANGED):
        ticket.deliver_squash_batch(project, "batch/b", [{"slug": "0001-x", "title": "X", "head": "HEAD"}])
    assert seen == [git(project, "rev-parse", "refs/heads/batch/b")]


def test_cli_deliver_commit_refuses(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    project = _project(tmp_path)
    slug, wt = _claimed(project, "widget")
    (wt / ".test-harness" / "frozen-net.txt").write_text("# format: frozen-net/1\n")
    commit(wt, "empty the manifest")
    monkeypatch.chdir(project)
    before = git(project, "rev-parse", "HEAD")
    with pytest.raises(RuntimeError, match=fn.MANIFEST_CHANGED):
        ticket._main(["deliver-commit", f"ticket/{slug}", slug, "Widget"])
    assert git(project, "rev-parse", "HEAD") == before


def test_cli_deliver_refuses(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                             capsys: pytest.CaptureFixture[str]) -> None:
    project = _project(tmp_path)
    slug, wt = _claimed(project, "widget")
    storage.get_backend(project).set_status(wt, slug[:4], "review-ready")
    (wt / NET).write_text("edited\n")
    commit(wt, "edit net")
    monkeypatch.chdir(project)
    before = git(project, "rev-parse", "HEAD")
    assert ticket._main(["deliver", slug]) == 1
    assert fn.CHANGED in capsys.readouterr().err
    assert git(project, "rev-parse", "HEAD") == before


def test_delivery_reads_the_raw_manifest_not_a_filtered_one(app: Path) -> None:
    freeze(app)
    wt = branch(app)
    (wt / NET).write_text("edited\n")
    commit(wt)
    # An unversioned smudge filter that empties the manifest must not hide the net.
    git(app, "config", "filter.hide.smudge", "true")
    info = app.parent / ".git" / "info"
    info.mkdir(exist_ok=True)
    (info / "attributes").write_text("frozen-net.txt filter=hide\n")
    assert refusal(app) == [fn.CHANGED]
