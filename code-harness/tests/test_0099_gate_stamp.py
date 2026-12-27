"""Ticket 0099 — the content digest and the gate stamp (FR-1, FR-2, FR-6, NFR-2)."""
from __future__ import annotations

import json
from pathlib import Path

from repo_support import git, make_repo, worktree

from lib import gate_stamp


def _top(app: Path) -> Path:
    return app.parent


# ── FR-2: the digest ─────────────────────────────────────────────────────────

def test_same_files_on_two_commits_have_the_same_digest(tmp_path: Path) -> None:
    app = make_repo(tmp_path / "r")
    top = _top(app)
    (app / "new.py").write_text("Y = 2\n")
    uncommitted = gate_stamp.digest(top)
    git(top, "add", "-A")
    git(top, "commit", "-qm", "two")
    assert gate_stamp.digest(top) == uncommitted


def test_a_worktree_with_the_same_files_has_the_same_digest(tmp_path: Path) -> None:
    app = make_repo(tmp_path / "r")
    other = worktree(app, "w")
    assert gate_stamp.digest(other.parent) == gate_stamp.digest(_top(app))


def test_untracked_and_edited_files_change_it(tmp_path: Path) -> None:
    top = _top(make_repo(tmp_path / "r"))
    first = gate_stamp.digest(top)
    (top / "app" / "extra.py").write_text("Z = 3\n")
    second = gate_stamp.digest(top)
    assert second != first
    (top / "app" / "mod.py").write_text("X = 9\n")
    assert gate_stamp.digest(top) not in (first, second)
    (top / "app" / "mod.py").unlink()
    assert gate_stamp.digest(top) not in (first, second)


def test_ignored_tickets_and_harness_paths_do_not_change_it(tmp_path: Path) -> None:
    app = make_repo(tmp_path / "r")
    top = _top(app)
    (top / ".gitignore").write_text("app/.worktrees/\n*.log\n")
    git(top, "add", "-A")
    git(top, "commit", "-qm", "ignore logs")
    first = gate_stamp.digest(top)
    (app / "run.log").write_text("noise\n")
    (app / ".tickets" / "_standards.md").write_text("edited status\n")
    (app / ".tickets" / "0001-x").mkdir()
    (app / ".tickets" / "0001-x" / "status.md").write_text("status: review-ready\n")
    (app / ".harness").mkdir()
    (app / ".harness" / "results.sarif").write_text("{}\n")
    (top / ".harness").mkdir()
    (top / ".harness" / "x").write_text("x\n")
    (app / "gate-findings.md").write_text("# Secrets — gate-findings\n")
    assert gate_stamp.digest(top) == first


def test_the_real_index_is_never_touched(tmp_path: Path) -> None:
    top = _top(make_repo(tmp_path / "r"))
    (top / "app" / "extra.py").write_text("Z = 3\n")
    index = top / ".git" / "index"
    before = index.read_bytes()
    gate_stamp.digest(top)
    assert index.read_bytes() == before
    assert git(top, "status", "--porcelain") == "?? app/extra.py"


def test_an_unborn_head_works(tmp_path: Path) -> None:
    top = tmp_path / "u"
    top.mkdir()
    git(top.parent, "init", "-q", "-b", "main", str(top))
    (top / "a.py").write_text("A = 1\n")
    first = gate_stamp.digest(top)
    assert first
    (top / "a.py").write_text("A = 2\n")
    assert gate_stamp.digest(top) != first


def test_changed_paths_names_what_moved(tmp_path: Path) -> None:
    top = _top(make_repo(tmp_path / "r"))
    before = gate_stamp.digest(top)
    (top / "app" / "mod.py").write_text("X = 2\n")
    after = gate_stamp.digest(top)
    assert gate_stamp.changed_paths(top, before, after) == ["app/mod.py"]


# ── FR-1 / NFR-2: keys, writing and reading ─────────────────────────────────

def test_key_is_outside_every_tree_and_per_directory(tmp_path: Path) -> None:
    app = make_repo(tmp_path / "r")
    other = worktree(app, "w")
    common = (_top(app) / ".git").resolve()
    main_path = gate_stamp.stamp_path(app)
    wt_path = gate_stamp.stamp_path(other)
    assert main_path is not None and wt_path is not None
    assert main_path != wt_path
    for path in (main_path, wt_path):
        assert path.parent == common / "harness" / "gate-stamps"
    assert gate_stamp.stamp_path(_top(app)) not in (main_path, None)


def test_outside_git_there_is_no_key(tmp_path: Path) -> None:
    assert gate_stamp.stamp_path(tmp_path) is None
    assert gate_stamp.record(tmp_path, tmp_path, "d", "promote", []) is None
    assert not list(tmp_path.iterdir())


def test_record_then_check_passes(tmp_path: Path) -> None:
    app = make_repo(tmp_path / "r")
    current = gate_stamp.digest(_top(app))
    assert gate_stamp.record(app, app, current, "promote", []) is None
    verdict = gate_stamp.check(app, app)
    assert verdict.ok, verdict.reason
    assert verdict.digest == current == verdict.stamped


def test_no_stamp_stale_digest_grading_change_and_block(tmp_path: Path) -> None:
    app = make_repo(tmp_path / "r")
    top = _top(app)
    verdict = gate_stamp.check(app, app)
    assert not verdict.ok and verdict.reason == "no stamp" and verdict.stamped is None

    gate_stamp.record(app, app, gate_stamp.digest(top), "promote", [])
    (app / "mod.py").write_text("X = 5\n")
    verdict = gate_stamp.check(app, app)
    assert not verdict.ok and verdict.reason == "stale digest"
    assert verdict.stamped and verdict.stamped != verdict.digest

    gate_stamp.record(app, app, gate_stamp.digest(top), "promote", [])
    (app / ".tickets" / "_standards.md").write_text("tighter\n")
    verdict = gate_stamp.check(app, app)
    assert not verdict.ok and verdict.reason == "changed grading files"

    gate_stamp.record(app, app, gate_stamp.digest(top), "block", ["python.test"])
    verdict = gate_stamp.check(app, app)
    assert not verdict.ok
    assert verdict.reason == "stamped outcome block (failing: python.test)"


def test_a_corrupt_stamp_is_no_stamp(tmp_path: Path) -> None:
    app = make_repo(tmp_path / "r")
    gate_stamp.record(app, app, gate_stamp.digest(_top(app)), "promote", [])
    path = gate_stamp.stamp_path(app)
    assert path is not None
    for junk in ("{not json", "[]", json.dumps({"digest": 3})):
        path.write_text(junk)
        assert gate_stamp.check(app, app).reason == "no stamp"


def test_the_grading_hash_reads_the_trusted_files(tmp_path: Path) -> None:
    trusted = tmp_path / "t"
    (trusted / ".tickets").mkdir(parents=True)
    base = gate_stamp.config_hash(trusted, branch=None)
    for rel in (".tickets/_standards.md", ".tickets/_thresholds.yaml", ".harness.toml"):
        (trusted / rel).write_text("x\n")
        changed = gate_stamp.config_hash(trusted, branch=None)
        assert changed != base
        base = changed
    (trusted / "other.txt").write_text("y\n")
    assert gate_stamp.config_hash(trusted, branch=None) == base


def test_writes_are_atomic(tmp_path: Path) -> None:
    app = make_repo(tmp_path / "r")
    gate_stamp.record(app, app, "d1", "promote", [])
    gate_stamp.record(app, app, "d2", "block", ["x"])
    path = gate_stamp.stamp_path(app)
    assert path is not None
    assert [p.name for p in path.parent.iterdir()] == [path.name]
    assert json.loads(path.read_text())["digest"] == "d2"


def test_uncommitted_lists_counted_changes_only(tmp_path: Path) -> None:
    app = make_repo(tmp_path / "r")
    top = _top(app)
    assert gate_stamp.uncommitted(top) == []
    (app / ".tickets" / "_standards.md").write_text("status edit\n")
    (app / "gate-findings.md").write_text("x\n")
    assert gate_stamp.uncommitted(top) == []
    (app / "mod.py").write_text("X = 2\n")
    (app / "new.py").write_text("N = 1\n")
    git(top, "mv", ".gitignore", "ignore.txt")
    assert sorted(gate_stamp.uncommitted(top)) == [
        ".gitignore", "app/mod.py", "app/new.py", "ignore.txt"]


def test_a_graded_file_renamed_into_an_excluded_path_is_uncommitted(tmp_path: Path) -> None:
    app = make_repo(tmp_path / "r")
    top = _top(app)
    git(top, "mv", "app/mod.py", "app/.tickets/mod.py")
    assert gate_stamp.uncommitted(top) == ["app/mod.py"]


def test_hidden_index_entries_cannot_be_digested(tmp_path: Path) -> None:
    import pytest

    app = make_repo(tmp_path / "r")
    top = _top(app)
    for flag in ("--assume-unchanged", "--skip-worktree"):
        git(top, "update-index", flag, "app/mod.py")
        with pytest.raises(gate_stamp.StampError, match="app/mod.py"):
            gate_stamp.digest(top)
        assert gate_stamp.check(app, app).reason.startswith("cannot digest")
        git(top, "update-index", flag.replace("--", "--no-", 1), "app/mod.py")
    gate_stamp.digest(top)



def test_an_intent_to_add_rename_lists_both_paths(tmp_path: Path) -> None:
    app = make_repo(tmp_path / "r")
    top = _top(app)
    (app / "mod.py").rename(app / "moved.py")
    git(top, "add", "-N", "app/moved.py")
    assert sorted(gate_stamp.uncommitted(top)) == ["app/mod.py", "app/moved.py"]


def test_an_unreadable_grading_file_fails_closed(tmp_path: Path) -> None:
    app = make_repo(tmp_path / "r")
    gate_stamp.record(app, app, gate_stamp.digest(_top(app)), "promote", [])
    standards = app / ".tickets" / "_standards.md"
    standards.unlink()
    standards.mkdir()  # reading a directory raises an OSError that is not FileNotFoundError
    verdict = gate_stamp.check(app, app)
    assert not verdict.ok and "cannot read the grading file" in verdict.reason
    assert "cannot read the grading file" in (gate_stamp.record(app, app, "d", "promote", []) or "")
