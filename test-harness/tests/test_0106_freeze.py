"""Ticket 0106 FR-5, FR-7, FR-12: freezing appends and refuses re-hashing;
verify-net anchors on the merge-base copy; unfreezing is the lead's, on main."""
from __future__ import annotations

from pathlib import Path

import pytest
from net_support import git, make_repo, script, sha

MANIFEST = Path(".test-harness") / "frozen-net.txt"


def freeze(top: Path, *patterns: str, cwd: Path | None = None):
    return script("freeze-net.sh", *patterns, cwd=cwd or top)


def entries(top: Path) -> list[str]:
    lines = (top / MANIFEST).read_text().splitlines()
    return [line.split("\t")[0] for line in lines if line and not line.startswith("#")]


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    top = make_repo(tmp_path / "repo")
    (top / "tests" / "test_b.py").write_text("def test_b():\n    pass\n")
    return top


def commit_all(top: Path, message: str = "net") -> None:
    git(top, "add", "-A")
    git(top, "commit", "-qm", message)


def test_freezing_a_then_b_keeps_both(repo: Path) -> None:
    assert freeze(repo, "tests/test_net.py").returncode == 0
    out = freeze(repo, "tests/test_b.py")
    assert out.returncode == 0, out.stderr
    assert entries(repo) == [str(repo / "tests" / "test_net.py"), str(repo / "tests" / "test_b.py")]
    assert (repo / ".test-harness" / "README.txt").read_text().count("Commit it") == 1


def test_refreezing_a_changed_file_is_refused(repo: Path) -> None:
    freeze(repo, "tests/test_net.py")
    before = (repo / MANIFEST).read_text()
    (repo / "tests" / "test_net.py").write_text("changed\n")
    out = freeze(repo, "tests/*.py")
    assert out.returncode == 1 and "test_net.py is already frozen" in out.stderr
    assert (repo / MANIFEST).read_text() == before


def test_a_glob_and_a_path_with_a_space(repo: Path) -> None:
    (repo / "tests" / "test c.py").write_text("x\n")
    out = freeze(repo, "tests/*.py")
    assert out.returncode == 0, out.stderr
    assert str(repo / "tests" / "test c.py") in entries(repo)
    assert len(entries(repo)) == 3


def test_a_pattern_matching_nothing_is_refused(repo: Path) -> None:
    out = freeze(repo, "tests/none_*.py")
    assert out.returncode == 1 and "nothing matches" in out.stderr


@pytest.mark.parametrize("name", ["tests/tset_b.py", "tests"])
def test_a_missing_file_or_a_directory_is_refused(repo: Path, name: str) -> None:
    out = freeze(repo, "tests/test_net.py", name)
    assert out.returncode == 1 and "is not a file" in out.stderr
    assert not (repo / MANIFEST).exists()


def test_a_path_outside_the_root_is_refused(repo: Path, tmp_path: Path) -> None:
    (tmp_path / "outside.py").write_text("x\n")
    out = freeze(repo, str(tmp_path / "outside.py"))
    assert out.returncode == 1 and "outside the project root" in out.stderr


def test_freezing_in_a_linked_worktree_is_refused(repo: Path, tmp_path: Path) -> None:
    linked = tmp_path / "linked"
    git(repo, "worktree", "add", "-q", "-b", "side", str(linked))
    out = freeze(linked, "tests/test_net.py")
    assert out.returncode == 1 and "linked worktree" in out.stderr


def test_an_ignored_manifest_is_refused(repo: Path) -> None:
    (repo / ".gitignore").write_text(".worktrees/\n.test-harness/\n")
    out = freeze(repo, "tests/test_net.py")
    assert out.returncode == 1 and "ignores" in out.stderr


# ── verify-net ───────────────────────────────────────────────────────────────

def frozen_branch(repo: Path, tmp_path: Path) -> Path:
    freeze(repo, "tests/test_net.py")
    commit_all(repo)
    linked = tmp_path / "linked"
    git(repo, "worktree", "add", "-q", "-b", "side", str(linked))
    return linked


def verify(cwd: Path, base: str = "main"):
    return script("verify-net.sh", base, cwd=cwd)


def test_an_untouched_net_verifies(repo: Path, tmp_path: Path) -> None:
    linked = frozen_branch(repo, tmp_path)
    out = verify(linked)
    assert out.returncode == 0, out.stderr
    assert verify(repo).returncode == 0


def test_a_shell_edit_in_a_worktree_fails(repo: Path, tmp_path: Path) -> None:
    linked = frozen_branch(repo, tmp_path)
    (linked / "tests" / "test_net.py").write_text("def test_a():\n    pass\n")
    out = verify(linked)
    assert out.returncode == 1 and "has changed" in out.stderr
    assert str(linked / "tests" / "test_net.py") in out.stderr


def test_a_deleted_net_file_fails(repo: Path, tmp_path: Path) -> None:
    linked = frozen_branch(repo, tmp_path)
    (linked / "tests" / "test_net.py").unlink()
    assert "is missing" in verify(linked).stderr


def test_a_rewritten_manifest_fails_even_when_committed(repo: Path, tmp_path: Path) -> None:
    linked = frozen_branch(repo, tmp_path)
    (linked / "tests" / "test_net.py").write_text("weakened\n")
    manifest = linked / MANIFEST
    manifest.write_text(f"{repo / 'tests' / 'test_net.py'}\t{sha(linked / 'tests' / 'test_net.py')}\n")
    commit_all(linked, "rewrite the net")
    out = verify(linked)
    assert out.returncode == 1 and "not identical" in out.stderr


def test_a_refreeze_after_a_shell_edit_still_fails(repo: Path, tmp_path: Path) -> None:
    freeze(repo, "tests/test_net.py")
    commit_all(repo)
    (repo / "tests" / "test_net.py").write_text("weakened\n")
    assert freeze(repo, "tests/test_net.py").returncode == 1
    assert verify(repo).returncode == 1


def test_no_net_in_history_is_a_notice(repo: Path) -> None:
    out = verify(repo)
    assert out.returncode == 0 and "no frozen net in history" in out.stdout


def test_a_manifest_never_committed_fails(repo: Path) -> None:
    # With no manifest anywhere in history, a working-tree one is still checked:
    # it has no committed anchor, so it cannot pass.
    assert freeze(repo, "tests/test_net.py").returncode == 0
    out = verify(repo)
    assert out.returncode == 1 and "absent at merge base" in out.stderr


def test_a_deleted_working_manifest_fails(repo: Path, tmp_path: Path) -> None:
    linked = frozen_branch(repo, tmp_path)
    (linked / MANIFEST).unlink()
    out = verify(linked)
    assert out.returncode == 1 and "not identical" in out.stderr


def test_a_base_ref_with_no_shared_history_is_refused(repo: Path) -> None:
    git(repo, "checkout", "-q", "--orphan", "unrelated")
    git(repo, "rm", "-rqf", ".")
    (repo / "other.txt").write_text("x\n")
    commit_all(repo, "unrelated")
    out = verify(repo, "main")
    assert out.returncode == 3 and "share no history" in out.stderr


def test_an_unknown_base_ref_is_refused(repo: Path) -> None:
    out = verify(repo, "origin/main")
    assert out.returncode == 3 and "origin/main" in out.stderr


# ── unfreeze ─────────────────────────────────────────────────────────────────

def test_unfreezing_on_main_commits_the_manifest_alone(repo: Path) -> None:
    freeze(repo, "tests/test_net.py", "tests/test_b.py")
    commit_all(repo)
    (repo / "src.py").write_text("X = 2\n")  # unrelated work stays uncommitted
    out = script("unfreeze-net.sh", "tests/test_b.py", cwd=repo)
    assert out.returncode == 0, out.stderr
    assert entries(repo) == [str(repo / "tests" / "test_net.py")]
    assert git(repo, "show", "--name-only", "--format=", "HEAD") == ".test-harness/frozen-net.txt"
    assert git(repo, "status", "--porcelain") == "M src.py"


def test_unfreezing_follows_origins_default_branch(repo: Path, tmp_path: Path) -> None:
    freeze(repo, "tests/test_net.py")
    commit_all(repo)
    git(repo, "branch", "-m", "develop")
    git(repo, "update-ref", "refs/remotes/origin/develop", "HEAD")
    git(repo, "symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/develop")
    assert script("unfreeze-net.sh", "tests/test_net.py", cwd=repo).returncode == 0


def test_unfreezing_off_the_base_branch_is_refused(repo: Path, tmp_path: Path) -> None:
    linked = frozen_branch(repo, tmp_path)
    out = script("unfreeze-net.sh", "tests/test_net.py", cwd=linked)
    assert out.returncode == 1 and "linked worktree" in out.stderr
    git(repo, "checkout", "-q", "-b", "ticket/x")
    out = script("unfreeze-net.sh", "tests/test_net.py", cwd=repo)
    assert out.returncode == 1 and "only on main or master" in out.stderr
