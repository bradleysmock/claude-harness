"""Ticket 0098 FR-1/FR-2 — the trusted directory comes from M, not the graded tree.

Layout: a repository whose top level holds the project ``app/``; ticket
worktrees live under ``<main>/app/.weland-worktrees/<slug>`` and are graded at
``<worktree>/app``.
"""
from __future__ import annotations

import subprocess
from pathlib import Path

import pytest
from repo_support import GIT, git, make_repo, worktree

from lib import trusted_root as tr


@pytest.fixture
def app(tmp_path: Path) -> Path:
    return make_repo(tmp_path / "repo")


# FR-1 — the anchor


def test_anchor_from_claude_project_dir(app: Path, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(app))
    monkeypatch.chdir(tmp_path)
    a = tr.anchor()
    assert a.root == app.resolve()
    assert a.main == app.parent.resolve()


def test_anchor_from_working_directory(app: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("CLAUDE_PROJECT_DIR", raising=False)
    monkeypatch.chdir(app)
    assert tr.anchor().main == app.parent.resolve()


def test_anchor_started_in_a_worktree_maps_to_main(app: Path) -> None:
    wt = worktree(app)
    assert tr.anchor(wt).main == app.parent.resolve()


def test_anchor_outside_git(tmp_path: Path) -> None:
    plain = tmp_path / "plain"
    plain.mkdir()
    a = tr.anchor(plain)
    assert a.main is None and a.common_dir is None


def test_anchor_bare_repository_with_worktree(tmp_path: Path) -> None:
    src = make_repo(tmp_path / "src").parent
    bare = tmp_path / "bare.git"
    subprocess.run(["git", "clone", "-q", "--bare", str(src), str(bare)], check=True)
    wt = tmp_path / "wt"
    git(bare, "worktree", "add", "-q", str(wt), "main")
    a = tr.anchor(wt)
    assert a.main == wt.resolve()
    trust = tr.resolve(a, wt / "app")
    assert trust.t == (wt / "app").resolve() and trust.trusted


def test_anchor_submodule(tmp_path: Path) -> None:
    sub_src = make_repo(tmp_path / "subsrc").parent
    sup = make_repo(tmp_path / "super").parent
    subprocess.run([*GIT, "-c", "protocol.file.allow=always", "-C", str(sup),
                    "submodule", "add", "-q", str(sub_src), "vendor"], check=True)
    a = tr.anchor(sup / "vendor")
    assert a.main == (sup / "vendor").resolve()
    assert tr.resolve(a, sup / "vendor" / "app").t == (sup / "vendor" / "app").resolve()


# FR-2 — mapping a graded directory onto T


def test_linked_worktree_maps_to_its_counterpart(app: Path) -> None:
    wt = worktree(app)
    trust = tr.resolve(tr.anchor(app), wt)
    assert trust.t == app.resolve()
    assert trust.trusted
    assert trust.offset == Path("app")
    assert trust.checkout is not None and trust.checkout.record and trust.checkout.record != "main"
    assert trust.checkout.head == git(wt, "rev-parse", "HEAD")


def test_worktree_outside_main_maps_to_its_counterpart(app: Path, tmp_path: Path) -> None:
    wt = worktree(app, "out", where=tmp_path / "elsewhere")
    assert tr.resolve(tr.anchor(app), wt).t == app.resolve()


def test_main_checkout_maps_to_itself(app: Path) -> None:
    trust = tr.resolve(tr.anchor(app), app)
    assert trust.t == app.resolve() and trust.trusted
    assert trust.checkout is not None and trust.checkout.record == "main"


@pytest.mark.parametrize("tamper", ["delete", "init", "redirect"])
def test_tampered_git_file_still_maps_to_counterpart(app: Path, tmp_path: Path, tamper: str) -> None:
    wt = worktree(app)
    dotgit = wt.parent / ".git"
    if tamper == "delete":
        dotgit.unlink()
    elif tamper == "init":
        dotgit.unlink()
        subprocess.run(["git", "init", "-q", str(wt.parent)], check=True)
    else:
        fake = make_repo(tmp_path / "fake").parent
        dotgit.write_text(f"gitdir: {fake / '.git'}\n")
    assert tr.resolve(tr.anchor(app), wt).t == app.resolve()


def test_pruned_worktree_record_is_a_trust_error(app: Path) -> None:
    wt = worktree(app)
    (wt.parent / ".git").unlink()
    git(app, "worktree", "prune")
    with pytest.raises(tr.TrustError, match="pruned"):
        tr.resolve(tr.anchor(app), wt)


def test_untracked_nested_dir_inside_a_worktree_is_a_trust_error(app: Path) -> None:
    wt = worktree(app)
    nested = wt / ".weland-worktrees" / "w" / "app"
    nested.mkdir(parents=True)
    with pytest.raises(tr.TrustError, match="inside the worktree"):
        tr.resolve(tr.anchor(app), nested)


def test_new_uncommitted_project_in_main_is_itself(app: Path) -> None:
    new = app.parent / "newproj"
    new.mkdir()
    trust = tr.resolve(tr.anchor(app), new)
    assert trust.t == new.resolve() and trust.trusted


def test_unborn_head_in_main_is_itself(tmp_path: Path) -> None:
    root = tmp_path / "fresh"
    subprocess.run(["git", "init", "-q", "-b", "main", str(root)], check=True)
    trust = tr.resolve(tr.anchor(root), root)
    assert trust.t == root.resolve() and trust.trusted
    assert tr.base_commit(trust) is None


def test_other_repository_is_untrusted(app: Path, tmp_path: Path) -> None:
    other = make_repo(tmp_path / "other")
    trust = tr.resolve(tr.anchor(app), other)
    assert trust.t == other.resolve()
    assert not trust.trusted


def test_plain_directory_is_itself_and_trusted(app: Path, tmp_path: Path) -> None:
    plain = tmp_path / "plain"
    plain.mkdir()
    trust = tr.resolve(tr.anchor(app), plain)
    assert trust.t == plain.resolve() and trust.trusted


def test_unreadable_worktree_list_is_a_trust_error(app: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    a = tr.anchor(app)
    real = tr._git

    def broken(cwd: Path, *args: str) -> subprocess.CompletedProcess[str]:
        if args[:2] == ("worktree", "list"):
            return subprocess.CompletedProcess(["git"], 128, "", "fatal: broken")
        return real(cwd, *args)

    monkeypatch.setattr(tr, "_git", broken)
    with pytest.raises(tr.TrustError, match="worktree list"):
        tr.resolve(a, app)


def test_git_timeout_is_a_trust_error(app: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def slow(*args: object, **kwargs: object) -> None:
        assert kwargs.get("timeout") == tr.GIT_TIMEOUT
        raise subprocess.TimeoutExpired("git", tr.GIT_TIMEOUT)

    monkeypatch.setattr(tr.subprocess, "run", slow)
    with pytest.raises(tr.TrustError):
        tr.anchor(app)


# FR-4 support — the merge base is read in M


def test_base_commit_uses_recorded_head_in_main(app: Path, tmp_path: Path) -> None:
    wt = worktree(app)
    (wt / "mod.py").write_text("X = 2\n")
    git(wt, "commit", "-qam", "change")
    seed = git(app, "rev-parse", "main")
    trust = tr.resolve(tr.anchor(app), wt)
    assert tr.base_commit(trust) == seed
    fake = make_repo(tmp_path / "fake").parent
    (wt.parent / ".git").write_text(f"gitdir: {fake / '.git'}\n")
    assert tr.base_commit(tr.resolve(tr.anchor(app), wt)) == seed


def test_pruned_worktree_under_a_detected_root_is_a_trust_error(app: Path) -> None:
    wt = worktree(app, "x", where=app / ".claude" / "worktrees" / "x")
    exclude = app.parent / ".git" / "info" / "exclude"
    exclude.write_text(exclude.read_text() + "/app/.claude/worktrees/\n")
    (wt.parent / ".git").unlink()
    git(app, "worktree", "prune")
    with pytest.raises(tr.TrustError, match="pruned"):
        tr.resolve(tr.anchor(app), wt)


def test_ignored_directory_in_main_is_a_trust_error(app: Path) -> None:
    (app.parent / ".gitignore").write_text("app/.weland-worktrees/\nbuild/\n")
    stray = app.parent / "build" / "out"
    stray.mkdir(parents=True)
    with pytest.raises(tr.TrustError):
        tr.resolve(tr.anchor(app), stray)


def test_check_ignore_fatal_exit_is_a_trust_error(app: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    a = tr.anchor(app)
    real = tr._git

    def fatal(cwd: Path, *args: str) -> subprocess.CompletedProcess[str]:
        if args[:1] == ("check-ignore",):
            return subprocess.CompletedProcess(["git"], 128, "", "fatal: pathspec")
        return real(cwd, *args)

    monkeypatch.setattr(tr, "_git", fatal)
    with pytest.raises(tr.TrustError, match="check-ignore"):
        tr.resolve(a, app.parent / "newproj")
