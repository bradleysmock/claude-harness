"""Ticket 0105 FR-1/FR-2: the retired-tests file, its lock and its format."""
from __future__ import annotations

import json
import multiprocessing
import subprocess
from pathlib import Path

import pytest

from lib import retired_tests as rt


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True,
                          check=True).stdout.strip()


@pytest.fixture
def t(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    empty = tmp_path / "gitconfig"
    empty.write_text("")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(empty))  # no global excludes file
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    return repo


def test_add_list_and_clear(t: Path) -> None:
    rt.add(t, "ticket/0001-a", ["tests/test_old.py::test_x"], "replaced by test_new", "lead@x.c")
    rt.add(t, "ticket/0002-b", ["tests/test_b.py::test_y"], "other", "lead@x.c")
    entries = rt.load(t)
    assert [(e.branch, e.test, e.reason, e.by) for e in entries] == [
        ("ticket/0001-a", "tests/test_old.py::test_x", "replaced by test_new", "lead@x.c"),
        ("ticket/0002-b", "tests/test_b.py::test_y", "other", "lead@x.c"),
    ]
    assert rt.for_branch(entries, "ticket/0001-a") == {"tests/test_old.py::test_x": "replaced by test_new"}
    data = json.loads((t / rt.REL).read_text())
    assert data["format"] == "retired-tests/1"
    assert rt.clear(t, "ticket/0001-a") == 1
    assert [e.branch for e in rt.load(t)] == ["ticket/0002-b"]


def test_re_adding_replaces_the_reason(t: Path) -> None:
    rt.add(t, "b", ["x"], "first", "a@b")
    rt.add(t, "b", ["x"], "second", "a@b")
    assert rt.for_branch(rt.load(t), "b") == {"x": "second"}


def test_no_file_is_empty_and_clearing_it_does_nothing(t: Path) -> None:
    assert rt.load(t) == []
    assert rt.clear(t, "b") == 0
    assert not (t / rt.REL).exists()
    assert rt.digest_for(t, "b") == rt.digest_for(t, "other")


@pytest.mark.parametrize("text", [
    "not json", "[]", '{"format": "retired-tests/2", "entries": []}',
    '{"format": "retired-tests/1", "entries": [{"branch": "b"}]}',
    '{"format": "retired-tests/1", "entries": "x"}',
])
def test_a_malformed_file_is_an_error(t: Path, text: str) -> None:
    (t / rt.REL).parent.mkdir(parents=True)
    (t / rt.REL).write_text(text)
    with pytest.raises(rt.RetiredTestsError, match=str(rt.REL)):
        rt.load(t)


@pytest.mark.parametrize("reason", ["", "two\nlines", "  "])
def test_the_reason_must_be_one_line(t: Path, reason: str) -> None:
    with pytest.raises(rt.RetiredTestsError, match="reason"):
        rt.add(t, "b", ["x"], reason, "a@b")


def test_the_digest_covers_only_the_branch(t: Path) -> None:
    before_a, before_b = rt.digest_for(t, "a"), rt.digest_for(t, "b")
    rt.add(t, "b", ["x"], "r", "a@b")
    assert rt.digest_for(t, "a") == before_a
    assert rt.digest_for(t, "b") != before_b


def _adder(t: str, n: int) -> None:
    for i in range(20):
        rt.add(Path(t), f"b{n}", [f"t{i}"], "r", "a@b")


def test_concurrent_writers_lose_nothing(t: Path) -> None:
    ctx = multiprocessing.get_context("spawn")
    procs = [ctx.Process(target=_adder, args=(str(t), n)) for n in range(3)]
    for p in procs:
        p.start()
    for p in procs:
        p.join(60)
    assert all(p.exitcode == 0 for p in procs)
    assert len(rt.load(t)) == 60


def _clearer(t: str) -> None:
    for _ in range(20):
        rt.clear(Path(t), "gone")


def test_an_add_racing_a_clear_loses_nothing(t: Path) -> None:
    rt.add(t, "gone", ["x"], "r", "a@b")
    ctx = multiprocessing.get_context("spawn")
    procs = [ctx.Process(target=_adder, args=(str(t), 0)), ctx.Process(target=_clearer, args=(str(t),))]
    for p in procs:
        p.start()
    for p in procs:
        p.join(60)
    assert all(p.exitcode == 0 for p in procs)
    assert sorted(e.test for e in rt.load(t)) == sorted(f"t{i}" for i in range(20))


def test_a_nested_project_is_excluded_at_its_offset(t: Path) -> None:
    app = t / "app"
    app.mkdir()
    rt.ensure_ignored(app)
    assert "/app/.harness/" in (t / ".git" / "info" / "exclude").read_text().splitlines()


def test_outside_git_ensure_ignored_refuses(tmp_path: Path) -> None:
    lone = tmp_path / "lone"
    lone.mkdir()
    with pytest.raises(rt.RetiredTestsError, match="not in a git checkout"):
        rt.ensure_ignored(lone)


def test_ensure_ignored_adds_harness_to_info_exclude(t: Path) -> None:
    rt.ensure_ignored(t)
    exclude = (t / ".git" / "info" / "exclude").read_text()
    assert "/.harness/" in exclude.splitlines()
    rt.ensure_ignored(t)  # idempotent
    assert (t / ".git" / "info" / "exclude").read_text().count("/.harness/") == 1


def test_ensure_ignored_refuses_when_still_tracked(t: Path) -> None:
    (t / ".harness").mkdir()
    (t / ".harness" / "retired-tests.json").write_text("{}")
    _git(t, "add", "-f", ".harness/retired-tests.json")
    with pytest.raises(rt.RetiredTestsError, match="tracked"):
        rt.ensure_ignored(t)


# ── expansion ────────────────────────────────────────────────────────────────

PY = {"tests/test_old.py::test_a", "tests/test_old.py::test_b[1]", "tests/test_old.py::test_b[2]",
      "tests/test_old.py::K::test_c", "tests/test_ab.py::t", "tests/sub/test_s.py::t"}


@pytest.mark.parametrize(("pattern", "expected"), [
    ("tests/test_old.py::test_a", ["tests/test_old.py::test_a"]),
    ("tests/test_old.py::test_b", ["tests/test_old.py::test_b[1]", "tests/test_old.py::test_b[2]"]),
    ("tests/test_old.py", ["tests/test_old.py::K::test_c", "tests/test_old.py::test_a",
                           "tests/test_old.py::test_b[1]", "tests/test_old.py::test_b[2]"]),
    ("tests/sub", ["tests/sub/test_s.py::t"]),
])
def test_python_patterns(pattern: str, expected: list[str]) -> None:
    assert rt.expand([pattern], PY, "python") == expected


def test_a_file_does_not_match_a_longer_name() -> None:
    assert rt.expand(["tests/test_a"], {"tests/test_ab.py::t"} | {"tests/test_a::x"}, "python") == ["tests/test_a::x"]
    with pytest.raises(rt.RetiredTestsError, match="matches no test"):
        rt.expand(["tests/test_a.py"], {"tests/test_ab.py::t"}, "python")


def test_go_patterns() -> None:
    present = {"pkg/a.TestX", "pkg/a.TestX/sub", "pkg/a.TestXY", "pkg/b.TestX"}
    assert rt.expand(["pkg/a.TestX"], present, "go") == ["pkg/a.TestX", "pkg/a.TestX/sub"]
    assert rt.expand(["pkg/a.TestX/sub"], present, "go") == ["pkg/a.TestX/sub"]


def test_rust_patterns_are_exact() -> None:
    present = {"crate::tests::a", "crate::tests::ab"}
    assert rt.expand(["crate::tests::a"], present, "rust") == ["crate::tests::a"]
    with pytest.raises(rt.RetiredTestsError):
        rt.expand(["crate::tests"], present, "rust")
