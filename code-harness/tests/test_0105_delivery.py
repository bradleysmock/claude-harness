"""Ticket 0105 FR-1, FR-2, FR-8: the lead's retire-tests command and clearing."""
from __future__ import annotations

import contextlib
import json
import subprocess
from pathlib import Path

import pytest
from gh_support import claim, git, make_repo
from test_0099_delivery import review_only  # noqa: F401 - autouse fixture

from gates import _baseline as bl
from lib import gate_stamp, ticket, trusted_root, worktrees
from lib import retired_tests as rt


@pytest.fixture(autouse=True)
def no_global_excludes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    empty = tmp_path / "gitconfig-empty"
    empty.write_text("")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(empty))


def seed_cache(project: Path, branch: str, present: set[str], language: str = "python") -> None:
    """What a gate run leaves: the merge-base baseline cache for ``branch``'s checkout."""
    checkout = worktrees.find(project, branch)
    assert checkout is not None
    trust = trusted_root.resolve(trusted_root.anchor(project), checkout)
    sha = trusted_root.base_commit(trust)
    assert sha
    offset = trust.offset or Path(".")
    path = bl.trusted_cache_path(trust, language, offset, sha, "xdist")
    bl.write_collection_cache(path, sha, bl.SuiteCollection.of(set(), present))


@pytest.fixture
def ticketed(tmp_path: Path) -> tuple[Path, str]:
    project = make_repo(tmp_path / "repo")
    slug, _ = claim(project)
    seed_cache(project, f"ticket/{slug}", {"tests/test_old.py::test_a", "tests/test_old.py::test_b[1]",
                                           "tests/test_keep.py::test_k"})
    return project, slug


def cli(project: Path, *argv: str) -> int:
    with contextlib.chdir(project):
        return ticket._main(list(argv))


def entries(project: Path) -> list[tuple[str, str, str]]:
    return [(e.branch, e.test, e.reason) for e in rt.load(worktrees.main_project_dir(project))]


def test_retire_expands_a_file_to_its_concrete_ids(ticketed, capsys) -> None:
    project, slug = ticketed
    code = cli(project, "retire-tests", slug[:4], "--reason", "replaced by new", "tests/test_old.py")
    assert code == 0
    assert entries(project) == [
        (f"ticket/{slug}", "tests/test_old.py::test_a", "replaced by new"),
        (f"ticket/{slug}", "tests/test_old.py::test_b[1]", "replaced by new"),
    ]
    assert "tests/test_old.py::test_a" in capsys.readouterr().out
    log = (worktrees.main_project_dir(project) / ".harness" / "audit.log")
    assert any(json.loads(line)["action"] == "retire-tests" for line in log.read_text().splitlines())
    excluded = subprocess.run(["git", "-C", str(project), "check-ignore", "-q", ".harness/x"])
    assert excluded.returncode == 0


@pytest.mark.parametrize("argv", [
    ["tests/test_old.py"],                                   # no reason
    ["--reason", "", "tests/test_old.py"],
    ["--reason", "r"],                                       # no test
    ["--reason", "r", "--list", "tests/test_old.py"],        # list with tests
    ["--reason", "r", "--clear"],                            # clear with a reason
])
def test_usage_errors(ticketed, argv: list[str]) -> None:
    project, slug = ticketed
    assert cli(project, "retire-tests", slug[:4], *argv) == 2
    assert entries(project) == []


def test_a_pattern_matching_nothing_is_refused(ticketed, capsys) -> None:
    project, slug = ticketed
    assert cli(project, "retire-tests", slug[:4], "--reason", "r", "tests/test_ab.py") == 1
    assert "matches no test" in capsys.readouterr().err
    assert entries(project) == []


def test_without_a_baseline_cache_it_says_to_run_the_gate(tmp_path: Path, capsys) -> None:
    project = make_repo(tmp_path / "repo")
    slug, _ = claim(project)
    assert cli(project, "retire-tests", slug[:4], "--reason", "r", "tests/x.py") == 1
    assert "run the gate" in capsys.readouterr().err


def test_list_and_clear(ticketed, capsys) -> None:
    project, slug = ticketed
    cli(project, "retire-tests", slug[:4], "--reason", "r", "tests/test_old.py::test_a")
    capsys.readouterr()
    assert cli(project, "retire-tests", slug[:4], "--list") == 0
    assert "tests/test_old.py::test_a\tr" in capsys.readouterr().out
    assert cli(project, "retire-tests", slug[:4], "--clear") == 0
    assert entries(project) == []


def test_a_batch_branch_is_named_explicitly(tmp_path: Path) -> None:
    project = make_repo(tmp_path / "repo")
    slug, _ = claim(project)
    worktrees.create(project, f"batch/{slug}", f"ticket/{slug}")
    seed_cache(project, f"batch/{slug}", {"tests/t.py::x"})
    assert cli(project, "retire-tests", slug[:4], "--branch", f"batch/{slug}", "--reason", "r",
                         "tests/t.py::x") == 0
    assert entries(project) == [(f"batch/{slug}", "tests/t.py::x", "r")]


def test_delivery_clears_the_branch(ticketed) -> None:
    project, slug = ticketed
    cli(project, "retire-tests", slug[:4], "--reason", "r", "tests/test_old.py::test_a")
    rt.add(worktrees.main_project_dir(project), "ticket/other", ["x"], "keep", "l@x")
    checkout = worktrees.find(project, f"ticket/{slug}")
    assert checkout is not None
    (checkout / "feature.py").write_text("F = 1\n")
    git(checkout, "add", "feature.py")
    git(checkout, "commit", "-qm", "feat: feature")
    gate_stamp.record(checkout, project, gate_stamp.digest(checkout), "promote", [],
                      branch=f"ticket/{slug}")  # what the server stamps: the retirements included
    ticket.deliver_commit(project, f"ticket/{slug}", slug, "Widget")
    ticket.deliver_publish(project, slug, f"ticket/{slug}")
    assert entries(project) == [("ticket/other", "x", "keep")]


@pytest.mark.parametrize("verb", ["cancel", "abandon"])
def test_cancel_and_abandon_clear_even_without_the_worktree(ticketed, verb: str) -> None:
    project, slug = ticketed
    cli(project, "retire-tests", slug[:4], "--reason", "r", "tests/test_old.py::test_a")
    checkout = worktrees.find(project, f"ticket/{slug}")
    git(project, "worktree", "remove", "--force", str(checkout))
    getattr(ticket, verb)(project, slug[:4])
    assert entries(project) == []


def test_a_batch_delivery_clears_the_batch_and_every_member(tmp_path: Path, monkeypatch) -> None:
    project = make_repo(tmp_path / "repo")
    slug, _ = claim(project)
    batch = worktrees.create(project, f"batch/{slug}", f"ticket/{slug}")
    (batch / "feature.py").write_text("F = 1\n")
    git(batch, "add", "feature.py")
    git(batch, "commit", "-qm", "feat: feature")
    t = worktrees.main_project_dir(project)
    rt.add(t, f"batch/{slug}", ["a"], "r", "l@x")
    rt.add(t, f"ticket/{slug}", ["b"], "r", "l@x")
    rt.add(t, "ticket/other", ["c"], "keep", "l@x")
    monkeypatch.setattr(ticket, "_refuse_ungated", lambda *a, **k: None)
    members = [{"slug": slug, "title": "Widget", "head": git(batch, "rev-parse", "HEAD")}]
    ticket.deliver_squash_batch(project, f"batch/{slug}", members)
    assert entries(project) == [("ticket/other", "c", "keep")]
