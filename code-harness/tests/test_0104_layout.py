"""Ticket 0104 FR-1..FR-5: the frozen-net layout comes from the trusted checkout.

A linked worktree's ``.git`` file is a file the build can rewrite. These tests
point it at a decoy repository, prune its record, or grade a directory the
trusted repository does not list, and check the gate never goes quiet.
"""
from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest
from test_0093_frozen_net import (  # noqa: F401 - anchor_env is an autouse fixture
    NET,
    anchor_env,
    codes,
    freeze,
    git,
    make_repo,
    worktree,
    write_manifest,
)

from gates import frozen_net as fn
from lib import test_harness_link as link
from lib import test_harness_paths as thp
from lib import trusted_root


def anchor_at(app: Path) -> None:
    os.environ["CLAUDE_PROJECT_DIR"] = str(app.parent)


def common(app: Path) -> Path:
    return Path(git(app, "rev-parse", "--path-format=absolute", "--git-common-dir"))


def point_at_decoy(wt: Path, tmp_path: Path) -> Path:
    """Rewrite ``wt``'s worktree ``.git`` file to a decoy repository's worktree record."""
    decoy = make_repo(tmp_path / "decoy")
    dw = decoy / ".worktrees" / "dw"
    git(decoy, "worktree", "add", "-q", "-b", "ticket/dw", str(dw))
    record = common(decoy) / "worktrees" / "dw"
    (wt.parent / ".git").write_text(f"gitdir: {record}\n")
    return decoy


@pytest.fixture
def app(tmp_path: Path) -> Path:
    project = make_repo(tmp_path / "repo")
    freeze(project)
    return project


def test_honest_worktree_layout_is_unchanged(app: Path) -> None:
    wt = worktree(app)
    layout = thp.resolve(wt)
    main = app.parent.resolve()
    assert (layout.main, layout.gated_top, layout.in_worktree) == (main, wt.parent.resolve(), True)
    assert layout.candidates == (main / "app", main)
    assert layout.head == git(wt, "rev-parse", "HEAD")
    assert fn.run_frozen_net_gate(wt).passed  # type: ignore[union-attr]  # None fails anyway


def test_a_decoy_git_file_does_not_hide_an_edited_frozen_file(app: Path, tmp_path: Path) -> None:
    wt = worktree(app)
    real_head = git(wt, "rev-parse", "HEAD")
    point_at_decoy(wt, tmp_path)
    anchor_at(app)
    (wt / NET).write_text("edited to pass\n")
    layout = thp.resolve(wt)
    assert layout.main == app.parent.resolve()
    assert layout.head == real_head
    assert codes(fn.run_frozen_net_gate(wt)) == [fn.CHANGED]


def test_a_decoy_on_the_base_commit_does_not_move_the_base(app: Path, tmp_path: Path) -> None:
    wt = worktree(app)
    (wt / "mod.py").write_text("X = 2\n")
    git(wt, "commit", "-qam", "branch work")
    real_head = git(wt, "rev-parse", "HEAD")
    point_at_decoy(wt, tmp_path)
    anchor_at(app)
    layout = thp.resolve(wt)
    assert layout.head == real_head
    assert thp.base_commit(layout) == git(app, "merge-base", real_head, "refs/heads/main")


def test_a_pruned_record_is_a_tool_error_not_the_main_checkout_path(app: Path) -> None:
    wt = worktree(app)
    shutil.rmtree(common(app) / "worktrees" / "w")
    (wt / NET).write_text("edited\n")
    write_manifest(wt, [wt / NET])  # the build re-hashes its own working manifest
    with pytest.raises(thp.LayoutError):
        thp.resolve(wt)
    assert codes(fn.run_frozen_net_gate(wt)) == [fn.TOOL_ERROR]


def test_an_unlisted_checkout_is_a_tool_error_when_the_base_tracks_a_manifest(
        app: Path, tmp_path: Path) -> None:
    other = tmp_path / "other"
    subprocess.run(["git", "clone", "-q", str(app.parent), str(other)], check=True)
    anchor_at(app)
    (other / "app" / thp.MANIFEST_REL).unlink()  # nothing near: only M's base can tell
    assert thp.manifest_near(other / "app", other) is False
    assert codes(fn.run_frozen_net_gate(other / "app")) == [fn.TOOL_ERROR]


def test_an_unlisted_checkout_without_any_net_adds_no_result(tmp_path: Path) -> None:
    app = make_repo(tmp_path / "repo")  # never frozen
    other = tmp_path / "other"
    subprocess.run(["git", "clone", "-q", str(app.parent), str(other)], check=True)
    anchor_at(app)
    assert fn.run_frozen_net_gate(other / "app") is None


def test_an_unborn_worktree_has_no_head(app: Path) -> None:
    path = app / ".worktrees" / "orphan"
    git(app, "worktree", "add", "-q", "--orphan", "-b", "ticket/orphan", str(path))
    (checkout,) = [c for c in trusted_root.checkouts(trusted_root.anchor()) if c.path == path.resolve()]
    assert checkout.head is None
    layout = thp.resolve(path)
    with pytest.raises(thp.LayoutError, match="has no commit"):
        thp.base_commit(layout)


def test_a_detached_worktree_grades_against_its_recorded_head(app: Path) -> None:
    path = app / ".worktrees" / "detached"
    git(app, "worktree", "add", "-q", "--detach", str(path))
    layout = thp.resolve(path / "app")
    assert layout.head == git(app, "rev-parse", "HEAD")
    assert fn.run_frozen_net_gate(path / "app").passed  # type: ignore[union-attr]


def test_a_worktree_nested_in_another_uses_its_own_record(app: Path) -> None:
    outer = worktree(app, "outer")
    inner = outer.parent / ".worktrees" / "inner"
    git(app, "worktree", "add", "-q", "-b", "ticket/inner", str(inner))
    layout = thp.resolve(inner / "app")
    assert layout.gated_top == inner.resolve()
    (inner / "app" / NET).write_text("edited\n")
    assert codes(fn.run_frozen_net_gate(inner / "app")) == [fn.CHANGED]


def test_an_unreadable_worktree_list_is_a_tool_error(app: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    wt = worktree(app)

    def broken(_anchor: trusted_root.Anchor) -> list[trusted_root.Checkout]:
        raise trusted_root.TrustError("git worktree list failed")

    monkeypatch.setattr(trusted_root, "checkouts", broken)
    with pytest.raises(thp.LayoutError, match="worktree list failed"):
        thp.resolve(wt)
    assert codes(fn.run_frozen_net_gate(wt)) == [fn.TOOL_ERROR]


def test_the_handoff_skips_assessments_for_an_unlisted_checkout(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    app = make_repo(tmp_path / "repo")
    other = tmp_path / "other"
    subprocess.run(["git", "clone", "-q", str(app.parent), str(other)], check=True)
    anchor_at(app)
    monkeypatch.setattr(link, "plugin_installed", lambda _config: True)
    monkeypatch.setattr(link, "touched_files", lambda _solution, _project: ["mod.py"])
    out = link.handoff(tmp_path, other / "app", tmp_path / "cfg")
    assert "assessments skipped" in out
    assert "not in a checkout the trusted repository lists" in out


def test_layout_errors_carry_the_trusted_main(app: Path, tmp_path: Path) -> None:
    other = tmp_path / "other"
    subprocess.run(["git", "clone", "-q", str(app.parent), str(other)], check=True)
    anchor_at(app)
    with pytest.raises(thp.LayoutError) as caught:
        thp.resolve(other / "app")
    assert caught.value.main == app.parent.resolve()
    assert caught.value.top == other.resolve()


def test_base_tracks_manifest(app: Path, tmp_path: Path) -> None:
    assert thp.base_tracks_manifest(app.parent.resolve()) is True
    fresh = make_repo(tmp_path / "fresh")
    assert thp.base_tracks_manifest(fresh.parent.resolve()) is False


def test_with_no_trusted_main_the_checkouts_own_base_still_counts(
        app: Path, tmp_path: Path) -> None:
    # The anchor is outside git, so no trusted main is known: the gated
    # checkout's own base branch tracks a manifest, and that must not pass.
    other = tmp_path / "other"
    subprocess.run(["git", "clone", "-q", str(app.parent), str(other)], check=True)
    outside = tmp_path / "not-a-repo"
    outside.mkdir()
    os.environ["CLAUDE_PROJECT_DIR"] = str(outside)
    (other / "app" / thp.MANIFEST_REL).unlink()
    with pytest.raises(thp.LayoutError) as caught:
        thp.resolve(other / "app")
    assert caught.value.main is None
    assert codes(fn.run_frozen_net_gate(other / "app")) == [fn.TOOL_ERROR]


def test_with_no_trusted_main_a_checkout_without_a_net_adds_no_result(tmp_path: Path) -> None:
    app = make_repo(tmp_path / "repo")  # never frozen
    outside = tmp_path / "not-a-repo"
    outside.mkdir()
    os.environ["CLAUDE_PROJECT_DIR"] = str(outside)
    assert fn.run_frozen_net_gate(app) is None


def test_own_base_tracks_manifest_fails_closed(app: Path, tmp_path: Path,
                                              monkeypatch: pytest.MonkeyPatch) -> None:
    assert thp.own_base_tracks_manifest(app.parent.resolve()) is True
    fresh = make_repo(tmp_path / "fresh")
    assert thp.own_base_tracks_manifest(fresh.parent.resolve()) is False

    def broken(*_a: object, **_k: object) -> object:
        raise OSError("git is gone")

    monkeypatch.setattr(thp, "_git", broken)
    assert thp.own_base_tracks_manifest(fresh.parent.resolve()) is True
