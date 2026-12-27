"""Ticket 0105 FR-3..FR-6: the test gates drop exactly the retired ids, read
only through the server's trust context."""
from __future__ import annotations

import time
from pathlib import Path

import pytest
from repo_support import git, make_repo, worktree

from gates import GateTimeoutConfig
from gates import _baseline as bl
from gates import python as pymod
from lib import retired_tests as rt
from lib import trusted_root as tr
from lib.models import GateError

BRANCH = "ticket/w"


@pytest.fixture
def app(tmp_path: Path) -> Path:
    app = make_repo(tmp_path / "repo")
    (app / "pyproject.toml").write_text("[project]\nname = 'app'\nversion = '0'\n")
    (app / "tests").mkdir()
    (app / "tests" / "test_old.py").write_text("def test_a():\n    pass\n\ndef test_b():\n    pass\n")
    (app / "tests" / "test_keep.py").write_text("def test_k():\n    pass\n\ndef test_other():\n    pass\n")
    git(app.parent, "add", "-A")
    git(app.parent, "commit", "-qm", "tests")
    return app


def _trust(app: Path, directory: Path) -> tr.Trust:
    return tr.resolve(tr.anchor(app), directory)


def _gate(app: Path, wt: Path):
    token = bl.TRUST.set(_trust(app, wt))
    try:
        return pymod._test_gate_dir(str(wt), GateTimeoutConfig(test_timeout_seconds=300))
    finally:
        bl.TRUST.reset(token)


def _removed(result) -> list[str]:
    return sorted(e.message.split(": ", 1)[0] for e in result.errors if e.code == "TEST_REMOVED")


def _delete_old(wt: Path, also: str | None = None) -> None:
    (wt / "tests" / "test_old.py").unlink()
    if also:
        (wt / "tests" / "test_keep.py").write_text("def test_k():\n    pass\n")
    git(wt, "add", "-A")
    git(wt, "commit", "-qm", "delete")


def test_checkouts_carry_their_branch(app: Path) -> None:
    wt = worktree(app)
    trust = _trust(app, wt)
    assert trust.branch == BRANCH
    assert _trust(app, app).branch == "main"
    git(wt, "checkout", "-q", "--detach")
    assert _trust(app, wt).branch is None


def test_a_retired_deletion_passes_and_others_still_fail(app: Path) -> None:
    wt = worktree(app)
    _delete_old(wt, also="test_other")
    failing = _gate(app, wt)
    assert _removed(failing) == ["tests/test_keep.py::test_other", "tests/test_old.py::test_a",
                                 "tests/test_old.py::test_b"]
    rt.add(app, BRANCH, ["tests/test_old.py::test_a", "tests/test_old.py::test_b"], "replaced", "l@x")
    result = _gate(app, wt)
    assert _removed(result) == ["tests/test_keep.py::test_other"]
    assert result.retired_tests == {"tests/test_old.py::test_a": "replaced",
                                    "tests/test_old.py::test_b": "replaced"}
    assert result.to_dict()["retired_tests"] == result.retired_tests


def test_retiring_every_deletion_passes(app: Path) -> None:
    wt = worktree(app)
    _delete_old(wt)
    rt.add(app, BRANCH, ["tests/test_old.py::test_a", "tests/test_old.py::test_b"], "r", "l@x")
    assert _gate(app, wt).passed


def test_another_branchs_entries_are_ignored(app: Path) -> None:
    wt = worktree(app)
    _delete_old(wt)
    rt.add(app, "ticket/other", ["tests/test_old.py::test_a", "tests/test_old.py::test_b"], "r", "l@x")
    assert len(_removed(_gate(app, wt))) == 2


def test_without_trust_nothing_is_retired(app: Path) -> None:
    wt = worktree(app)
    rt.add(app, BRANCH, ["tests/test_old.py::test_a"], "r", "l@x")
    assert bl.retirements() == ({}, None)
    token = bl.TRUST.set(_trust(app, wt))
    try:
        assert bl.retirements() == ({"tests/test_old.py::test_a": "r"}, None)
    finally:
        bl.TRUST.reset(token)


def test_a_detached_checkout_retires_nothing(app: Path) -> None:
    wt = worktree(app)
    rt.add(app, BRANCH, ["tests/test_old.py::test_a"], "r", "l@x")
    git(wt, "checkout", "-q", "--detach")
    token = bl.TRUST.set(_trust(app, wt))
    try:
        assert bl.retirements() == ({}, None)
    finally:
        bl.TRUST.reset(token)


def test_the_graded_trees_file_is_never_read(app: Path) -> None:
    wt = worktree(app)
    (wt / ".harness").mkdir()
    rt.add(wt, BRANCH, ["tests/test_old.py::test_a"], "planted", "l@x")
    token = bl.TRUST.set(_trust(app, wt))
    try:
        assert bl.retirements() == ({}, None)
    finally:
        bl.TRUST.reset(token)


def _removed_error(tid: str) -> GateError:
    return GateError(message=f"{tid}: removed", file=None, line=None, column=None,
                     code="TEST_REMOVED", severity="error")


def _delta(retired: dict[str, str] | None, present: set[str]):
    baseline = bl.SuiteCollection.of(set(), {"a", "b", "c"})
    return bl.build_delta_result("test", time.monotonic(), present, {}, baseline,
                                 removed_error=_removed_error, retired=retired)


def test_only_exact_ids_are_dropped_and_unused_ones_are_reported() -> None:
    result = _delta({"a": "r", "c": "r2"}, {"c"})
    assert [e.message for e in result.errors] == ["b: removed"]
    assert result.retired_tests == {"a": "r"}
    assert result.retired_unused == ["c"]
    assert result.to_dict()["retired_unused"] == ["c"]


def test_no_retirements_emit_no_fields() -> None:
    d = _delta({}, {"a", "b", "c"}).to_dict()
    assert "retired_tests" not in d and "retired_unused" not in d


def test_a_malformed_file_is_a_tool_error(app: Path) -> None:
    wt = worktree(app)
    (app / rt.REL).parent.mkdir(parents=True, exist_ok=True)
    (app / rt.REL).write_text("{broken")
    token = bl.TRUST.set(_trust(app, wt))
    try:
        result = _delta(None, {"a", "b", "c"})  # the Go and Rust gates read it the same way
    finally:
        bl.TRUST.reset(token)
    assert not result.passed
    assert [e.code for e in result.errors] == ["TOOL_ERROR"]
    assert "retired-tests.json" in result.errors[0].message


def test_the_cache_lists_present_ids_for_every_variant_and_run_dir(app: Path) -> None:
    wt = worktree(app)
    trust = _trust(app, wt)
    sha = "f" * 40
    one = bl.trusted_cache_path(trust, "python", Path("app"), sha)
    two = bl.trusted_cache_path(trust, "python", Path("app/sub"), sha, "xdist")
    gone = bl.trusted_cache_path(trust, "go", Path("app"), "e" * 40)
    bl.write_collection_cache(one, sha, bl.SuiteCollection.of(set(), {"t::a"}))
    bl.write_collection_cache(two, sha, bl.SuiteCollection.of(set(), {"t::b"}))
    bl.write_collection_cache(gone, "e" * 40, bl.SuiteCollection.of(set(), {"pkg.TestX"}))
    assert trust.common_dir is not None and trust.checkout is not None
    assert bl.cached_present(trust.common_dir, trust.checkout.record, sha) == {
        "python": {"t::a", "t::b"}}
    assert bl.cached_present(trust.common_dir, "nope", sha) == {}


def test_an_unlisted_directory_retires_nothing(app: Path, tmp_path: Path) -> None:
    rt.add(app, BRANCH, ["tests/test_old.py::test_a"], "r", "l@x")
    stray = app / ".worktrees" / "stray"  # in the worktree root, but no listed worktree holds it
    stray.mkdir(parents=True)
    with pytest.raises(tr.TrustError, match="no worktree M lists holds it"):
        _trust(app, stray)  # never graded with trust, so never sees a retirement
    outside = tmp_path / "outside"
    outside.mkdir()
    trust = _trust(app, outside)
    assert trust.checkout is None and trust.branch is None
    token = bl.TRUST.set(trust)
    try:
        assert bl.retirements() == ({}, None)
    finally:
        bl.TRUST.reset(token)


def test_a_test_reaching_the_baseline_after_retirement_still_fails(app: Path) -> None:
    wt = worktree(app)
    rt.add(app, BRANCH, ["tests/test_old.py::test_a", "tests/test_old.py::test_b"], "r", "l@x")
    # main gains a test in the retired file; the branch rebases and deletes the file
    (app / "tests" / "test_old.py").write_text(
        "def test_a():\n    pass\n\ndef test_b():\n    pass\n\ndef test_late():\n    pass\n")
    git(app.parent, "commit", "-qam", "late test")
    git(wt, "rebase", "-q", "main")
    _delete_old(wt)
    result = _gate(app, wt)
    assert _removed(result) == ["tests/test_old.py::test_late"]
    assert sorted(result.retired_tests) == ["tests/test_old.py::test_a", "tests/test_old.py::test_b"]
