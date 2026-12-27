"""Ticket 0105 FR-7: the stamp's grading hash covers this branch's retirements only."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from repo_support import git, make_repo, worktree

from lib import gate_stamp, retired_tests, server
from lib import trusted_root as tr
from lib.models import GateResult

BRANCH = "ticket/w"


@pytest.fixture
def app(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    app = make_repo(tmp_path / "repo")
    (app / "pyproject.toml").write_text("[project]\nname = 'app'\nversion = '0'\n")
    git(app.parent, "add", "-A")
    git(app.parent, "commit", "-qm", "pyproject")
    a = tr.anchor(app)
    monkeypatch.setattr(server, "_anchor", lambda: a)
    return app


def _suite(monkeypatch: pytest.MonkeyPatch, during=None) -> None:
    def fake(stack: object, directory: str, **kwargs: Any) -> list[GateResult]:
        if during is not None:
            during()
        return [GateResult(gate="lint", passed=True, errors=[], duration_ms=1)]

    monkeypatch.setattr(server, "run_suite_on_dir", fake)


def _run(directory: Path) -> dict[str, Any]:
    return json.loads(server.gate_run_on_dir(str(directory), "auto", str(directory)))


def _check(app: Path, wt: Path) -> gate_stamp.Verdict:
    trust = tr.resolve(tr.anchor(app), wt)
    with gate_stamp.pinned_for(trust):
        return gate_stamp.check(wt, trust.t, branch=trust.branch)


def test_the_hash_depends_only_on_the_named_branch(app: Path) -> None:
    before = gate_stamp.config_hash(app, branch=BRANCH)
    retired_tests.add(app, "ticket/other", ["t::a"], "r", "l@x")
    assert gate_stamp.config_hash(app, branch=BRANCH) == before
    retired_tests.add(app, BRANCH, ["t::a"], "r", "l@x")
    assert gate_stamp.config_hash(app, branch=BRANCH) != before


def test_a_malformed_file_is_a_stamp_error(app: Path) -> None:
    (app / retired_tests.REL).parent.mkdir(parents=True, exist_ok=True)
    (app / retired_tests.REL).write_text("nope")
    with pytest.raises(gate_stamp.StampError, match="retired-tests"):
        gate_stamp.config_hash(app, branch=BRANCH)


def test_another_branch_keeps_the_stamp_and_this_branch_stales_it(app: Path, monkeypatch) -> None:
    wt = worktree(app)
    _suite(monkeypatch)
    _run(wt)
    assert _check(app, wt).ok
    retired_tests.add(app, "ticket/other", ["t::a"], "r", "l@x")
    assert _check(app, wt).ok
    retired_tests.add(app, BRANCH, ["t::a"], "r", "l@x")
    verdict = _check(app, wt)
    assert not verdict.ok and verdict.reason == "changed grading files"


def test_a_change_for_this_branch_mid_run_is_not_stamped(app: Path, monkeypatch) -> None:
    wt = worktree(app)
    _suite(monkeypatch, during=lambda: retired_tests.add(app, BRANCH, ["t::a"], "r", "l@x"))
    payload = _run(wt)
    assert "grading files changed" in payload["stamp_write_failed"]
