"""Ticket 0099 FR-1 — gate_run_on_dir stamps its verdict against the files it graded."""
from __future__ import annotations

import importlib.util
import json
import shutil
from pathlib import Path
from typing import Any

import pytest
from repo_support import git, make_repo, worktree

from gates import _outputs
from lib import gate_stamp, server
from lib import trusted_root as tr
from lib.models import GateError, GateResult


def _ok(gate: str, skipped: bool = False) -> GateResult:
    return GateResult(gate=gate, passed=True, errors=[], duration_ms=1, skipped=skipped)


def _fail(gate: str) -> GateResult:
    return GateResult(gate=gate, passed=False, errors=[GateError(
        message="boom", file=None, line=None, column=None, code="X", severity="error")],
        duration_ms=1)


@pytest.fixture
def app(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    app = make_repo(tmp_path / "repo")
    (app / "pyproject.toml").write_text("[project]\nname = 'app'\nversion = '0'\n")
    git(app.parent, "add", "-A")
    git(app.parent, "commit", "-qm", "pyproject")
    a = tr.anchor(app)
    monkeypatch.setattr(server, "_anchor", lambda: a)
    return app


def _suite(monkeypatch: pytest.MonkeyPatch, results: list[GateResult], during=None) -> list[Any]:
    seen: list[Any] = []

    def fake(stack: object, directory: str, **kwargs: Any) -> list[GateResult]:
        seen.append(_outputs.RUN_DIR.get())
        if during is not None:
            during(Path(directory))
        return list(results)

    monkeypatch.setattr(server, "run_suite_on_dir", fake)
    return seen


def _run(directory: Path, language: str = "auto", **kwargs: Any) -> dict[str, Any]:
    return json.loads(server.gate_run_on_dir(str(directory), language, str(directory), **kwargs))


@pytest.mark.parametrize("where", ["main", "worktree"])
def test_a_passing_run_stamps_promote(app: Path, monkeypatch, where: str) -> None:
    directory = app if where == "main" else worktree(app)
    _suite(monkeypatch, [_ok("lint"), _ok("test")])
    payload = _run(directory)
    assert payload["promotion"]["outcome"] == "promote"
    assert "stamp_write_failed" not in payload
    assert gate_stamp.check(directory, app).ok


def test_a_full_failing_run_stamps_block_with_its_gates(app: Path, monkeypatch) -> None:
    _suite(monkeypatch, [_ok("lint"), _fail("test")])
    _run(app, fail_fast=False)
    stamp = gate_stamp.read(app)
    assert stamp is not None
    assert stamp["outcome"] == "block" and stamp["failing"] == ["python.test"]
    assert gate_stamp.check(app, app).reason == "stamped outcome block (failing: python.test)"


def test_a_fail_fast_run_stamps_block(app: Path, monkeypatch) -> None:
    _suite(monkeypatch, [_fail("lint")])
    _run(app)
    stamp = gate_stamp.read(app)
    assert stamp is not None and stamp["outcome"] == "block"


def test_an_explicit_language_writes_no_stamp(app: Path, monkeypatch) -> None:
    _suite(monkeypatch, [_ok("lint")])
    _run(app, language="python")
    assert gate_stamp.read(app) is None


def test_an_edit_during_the_run_is_not_credited(app: Path, monkeypatch) -> None:
    def edit(directory: Path) -> None:
        (directory / "mod.py").write_text("X = 'changed mid-run'\n")

    _suite(monkeypatch, [_ok("lint")], during=edit)
    payload = _run(app)
    assert gate_stamp.read(app) is None
    assert "app/mod.py" in payload["stamp_write_failed"]


def test_a_scoped_run_keeps_an_earlier_promote(app: Path, monkeypatch) -> None:
    _suite(monkeypatch, [_ok("lint")])
    _run(app)
    first = gate_stamp.read(app)
    _suite(monkeypatch, [_ok("lint", skipped=True)])
    payload = _run(app, changed_files=["README.md"])
    assert payload.get("any_skipped") is True
    assert gate_stamp.read(app) == first


def test_a_write_failure_is_reported(app: Path, monkeypatch) -> None:
    _suite(monkeypatch, [_ok("lint")])
    monkeypatch.setattr(gate_stamp, "record", lambda *a, **k: "cannot write: disk full")
    assert _run(app)["stamp_write_failed"] == "cannot write: disk full"


def test_outside_git_nothing_is_written(tmp_path: Path, monkeypatch) -> None:
    plain = tmp_path / "plain"
    plain.mkdir()
    (plain / "pyproject.toml").write_text("[project]\nname = 'p'\nversion = '0'\n")
    a = tr.anchor(plain)
    monkeypatch.setattr(server, "_anchor", lambda: a)
    seen = _suite(monkeypatch, [_ok("lint")])
    payload = _run(plain)
    assert "stamp_write_failed" not in payload
    assert seen == [None]
    assert sorted(p.name for p in plain.iterdir()) == ["pyproject.toml"]


def test_each_run_gets_its_own_output_dir_under_the_common_dir(app: Path, monkeypatch) -> None:
    seen = _suite(monkeypatch, [_ok("lint")])
    _run(app)
    _run(app)
    base = (app.parent / ".git" / "harness" / "gate-runs").resolve()
    assert len(set(seen)) == 2
    for run in seen:
        assert run.parent == base and not run.exists()


def test_overlapping_runs_use_separate_paths(tmp_path: Path) -> None:
    with _outputs.run_outputs(tmp_path) as one, _outputs.run_outputs(tmp_path) as two:
        assert one != two
        env = _outputs.env()
        assert env is not None and env["COVERAGE_FILE"].startswith(str(two))
    assert _outputs.env() is None


def test_node_coverage_tools_write_into_the_run_dir(tmp_path: Path) -> None:
    from gates import coverage

    assert _outputs.node_coverage_flags("nyc") == []
    with _outputs.run_outputs(tmp_path) as run:
        for tool, flags in (("nyc", ("--temp-dir", "--report-dir")),
                            ("c8", ("--temp-directory", "--reports-dir"))):
            cmd = coverage._build_command("typescript", "/x", tool)
            for flag in flags:
                assert cmd[cmd.index(flag) + 1].startswith(str(run))


def test_a_real_python_run_leaves_the_tree_unchanged(tmp_path: Path, monkeypatch) -> None:
    app = make_repo(tmp_path / "real")
    (app / "pyproject.toml").write_text("[project]\nname = 'app'\nversion = '0'\n")
    (app / "test_mod.py").write_text("import mod\n\n\ndef test_x() -> None:\n    assert mod.X == 1\n")
    if importlib.util.find_spec("pytest_cov") is not None:
        (app / ".tickets" / "_thresholds.yaml").write_text("min_coverage_python: 1\n")
    git(app.parent, "add", "-A")
    git(app.parent, "commit", "-qm", "real")
    a = tr.anchor(app)
    monkeypatch.setattr(server, "_anchor", lambda: a)
    before = gate_stamp.digest(app)
    payload = json.loads(server.gate_run_on_dir(str(app), "auto", str(app), fail_fast=False))
    assert "stamp_write_failed" not in payload, payload
    assert gate_stamp.digest(app) == before
    assert gate_stamp.read(app) is not None
    leftovers = {p.name for p in app.rglob("*")} & {
        "__pycache__", ".coverage", ".mypy_cache", ".ruff_cache", ".pytest_cache"}
    assert leftovers == set()


def test_grading_files_changed_during_the_run_are_not_credited(app: Path, monkeypatch) -> None:
    def tighten(_directory: Path) -> None:
        (app / ".tickets" / "_standards.md").write_text("tightened mid-run\n")

    _suite(monkeypatch, [_ok("lint")], during=tighten)
    payload = _run(app)
    assert payload["stamp_write_failed"] == "the grading files changed during the run"
    assert gate_stamp.read(app) is None


def test_an_unwritable_run_dir_still_returns_a_payload(app: Path, monkeypatch) -> None:
    def refuse(_common):
        raise PermissionError("read-only common dir")

    monkeypatch.setattr(_outputs, "run_outputs", refuse)
    _suite(monkeypatch, [_ok("lint")])
    payload = _run(app)
    assert payload["promotion"]["outcome"] == "promote"
    assert "read-only common dir" in payload["stamp_write_failed"]
    assert gate_stamp.read(app) is None


@pytest.mark.skipif(not (shutil.which("npm") and (shutil.which("nyc") or shutil.which("c8"))),
                    reason="needs npm and nyc or c8")
def test_a_real_typescript_run_leaves_the_tree_unchanged(tmp_path: Path, monkeypatch) -> None:
    app = make_repo(tmp_path / "ts")
    (app / "mod.py").unlink()
    (app / "package.json").write_text(
        '{"name": "app", "version": "0.0.0", "scripts": {"test": "node test.js"}}\n')
    (app / "tsconfig.json").write_text('{"compilerOptions": {"noEmit": true}}\n')
    (app / "index.ts").write_text("export const x: number = 1;\n")
    (app / "test.js").write_text("require('assert').strictEqual(1, 1);\n")
    (app / ".tickets" / "_thresholds.yaml").write_text("min_coverage_js: 1\n")
    git(app.parent, "add", "-A")
    git(app.parent, "commit", "-qm", "ts")
    a = tr.anchor(app)
    monkeypatch.setattr(server, "_anchor", lambda: a)
    before = gate_stamp.digest(app)
    payload = json.loads(server.gate_run_on_dir(str(app), "auto", str(app), fail_fast=False))
    assert "stamp_write_failed" not in payload, payload
    assert gate_stamp.digest(app) == before
    leftovers = {p.name for p in app.rglob("*")} & {".nyc_output", "coverage"}
    assert leftovers == set()
