"""Ticket 0098 FR-2/3/5/6/8/9, NFR-1 — gate_run_on_dir grades with M's configuration."""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
from repo_support import git, make_repo, worktree

from gates import GateTimeoutConfig
from lib import server
from lib import trusted_root as tr
from lib.models import GateError, GateResult

STD = ".weland/_standards.md"


def _gates(text: str) -> str:
    return f"# Standards\n\n```gates\n{text}\n```\n"


def _ok(gate: str) -> GateResult:
    return GateResult(gate=gate, passed=True, errors=[], duration_ms=1)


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


@pytest.fixture
def wt(app: Path) -> Path:
    return worktree(app)


def _capture(monkeypatch: pytest.MonkeyPatch, results: list[GateResult] | None = None) -> list[dict[str, Any]]:
    calls: list[dict[str, Any]] = []

    def fake(stack: object, directory: str, **kwargs: Any) -> list[GateResult]:
        calls.append({"stack": str(stack), "directory": directory, **kwargs})
        return list(results) if results is not None else [_ok("lint")]

    monkeypatch.setattr(server, "run_suite_on_dir", fake)
    return calls


def _run(directory: Path, project_root: Path | None = None, **kwargs: Any) -> dict[str, Any]:
    out = server.gate_run_on_dir(str(directory), "auto", str(project_root or directory), **kwargs)
    return json.loads(out)


# FR-3 — configuration comes from T


def test_worktree_overrides_are_ignored_and_main_overrides_apply(app: Path, wt: Path, monkeypatch) -> None:
    calls = _capture(monkeypatch)
    (wt / STD).write_text(_gates('python.test = "true"\nparallel_gate_limit = 9'))
    (app / STD).write_text(_gates('python.lint = "ruff check --select E"'))
    for project_root in (wt, app):
        _run(wt, project_root)
    for call in calls:
        assert call["overrides"] == {"lint": ["ruff", "check", "--select", "E"]}
        assert "max_workers" not in call
        assert call["standards_path"] == str(app.resolve() / STD)
        assert call["config_dir"] == str(app.resolve())


def test_malformed_worktree_standards_are_ignored(app: Path, wt: Path, monkeypatch) -> None:
    _capture(monkeypatch)
    (wt / STD).write_text(_gates("this is = = not valid ["))
    payload = _run(wt)
    assert payload["passed"] is True


def test_malformed_main_standards_name_the_trusted_file(app: Path, wt: Path, monkeypatch) -> None:
    _capture(monkeypatch)
    (app / STD).write_text(_gates("python.nonsense = \"x\""))
    payload = _run(wt)
    assert payload["passed"] is False
    assert payload["gates"][0]["errors"][0]["code"] == "CONFIG_ERROR"
    assert payload["gates"][0]["errors"][0]["file"] == str(app.resolve() / STD)
    assert payload["promotion"]["outcome"] == "block"


def test_external_gates_and_policy_come_from_main(app: Path, wt: Path, monkeypatch) -> None:
    calls = _capture(monkeypatch, [_fail("lint")])
    (wt / STD).write_text(_gates(
        '[policy]\npython.lint.on_block = "warn"\n\n[external_gates]\n'
        'evil = { command = "true" }'))
    payload = _run(wt, fail_fast=False)
    assert "external_gates" not in calls[0]
    assert payload["promotion"]["outcome"] == "block"
    (app / STD).write_text(_gates('[policy]\npython.lint.on_block = "warn"'))
    payload = _run(wt, fail_fast=False)
    assert payload["promotion"]["outcome"] == "promote"


def test_harness_toml_comes_from_main(app: Path, wt: Path, monkeypatch) -> None:
    calls = _capture(monkeypatch)
    (wt / ".weland" / "config.toml").write_text("test_timeout_seconds = 1\n")
    _run(wt)
    assert calls[-1]["config"] is None
    (app / ".weland" / "config.toml").write_text("test_timeout_seconds = 77\n")
    _run(wt)
    assert isinstance(calls[-1]["config"], GateTimeoutConfig)
    assert calls[-1]["config"].test_timeout_seconds == 77


def test_sarif_opt_in_comes_from_main(app: Path, wt: Path, monkeypatch) -> None:
    _capture(monkeypatch)
    (wt / STD).write_text("sarif_output: true\n")
    _run(wt, fail_fast=False)
    assert not (wt / ".weland" / "results.sarif").exists()
    (app / STD).write_text("sarif_output: true\n")
    _run(wt, fail_fast=False)
    assert (wt / ".weland" / "results.sarif").exists()


def test_missing_trusted_dir_means_defaults_and_creates_nothing(app: Path, wt: Path, monkeypatch) -> None:
    calls = _capture(monkeypatch)
    new = wt.parent / "newproj"
    new.mkdir()
    (new / "pyproject.toml").write_text("[project]\nname='n'\nversion='0'\n")
    (new / ".weland").mkdir()
    (new / STD).write_text(_gates('python.test = "true"'))
    payload = _run(new)
    assert payload["passed"] is True
    assert "overrides" not in calls[0]
    assert not (app.parent / "newproj").exists()


def test_project_root_naming_the_worktree_changes_nothing(app: Path, wt: Path, monkeypatch) -> None:
    calls = _capture(monkeypatch)
    _run(wt, project_root=wt)
    assert calls[0]["config_dir"] == str(app.resolve())


# FR-2 — trust failures


def test_pruned_worktree_is_a_config_error(app: Path, wt: Path, monkeypatch) -> None:
    calls = _capture(monkeypatch)
    (wt.parent / ".git").unlink()
    git(app, "worktree", "prune")
    payload = _run(wt)
    assert calls == []
    assert payload["passed"] is False
    assert payload["gates"][0]["errors"][0]["code"] == "CONFIG_ERROR"
    assert payload["promotion"]["outcome"] == "block"


def test_other_repository_runs_untrusted_and_blocks(app: Path, tmp_path: Path, monkeypatch) -> None:
    calls = _capture(monkeypatch)
    other = make_repo(tmp_path / "other")
    (other / "pyproject.toml").write_text("[project]\nname='o'\nversion='0'\n")
    payload = _run(other)
    assert payload["passed"] is True
    assert calls[0]["standards_path"] == str(other.resolve() / STD)
    assert payload["promotion"]["outcome"] == "block"
    assert any("untrusted configuration" in r for r in payload["promotion"]["reasons"])


def test_plain_directory_promotes(app: Path, tmp_path: Path, monkeypatch) -> None:
    _capture(monkeypatch)
    plain = tmp_path / "plain"
    plain.mkdir()
    (plain / "pyproject.toml").write_text("[project]\nname='p'\nversion='0'\n")
    assert _run(plain)["promotion"]["outcome"] == "promote"


# FR-5 — outputs stay in directory


def test_coverage_sidecar_root_is_the_graded_directory(app: Path, wt: Path, monkeypatch) -> None:
    from gates import _append_coverage_gate
    seen: dict[str, Any] = {}

    def fake_cov(directory: str, language: str, standards_path: str, base_ref: str, **kw: Any) -> GateResult:
        seen.update(standards_path=standards_path, **kw)
        return _ok("coverage")

    monkeypatch.setattr("gates.coverage.run_coverage_gate", fake_cov)
    results: list[GateResult] = []
    _append_coverage_gate(results, "python", str(wt), str(app / STD), "main",
                          sidecar_standards=str(wt / STD))
    assert seen["standards_path"] == str(app / STD)
    assert seen["sidecar_standards"] == str(wt / STD)


# FR-6 — every payload carries promotion


def test_promotion_on_pass(app: Path, monkeypatch) -> None:
    _capture(monkeypatch)
    assert _run(app)["promotion"] == {
        "outcome": "promote", "blocking_gates": [], "reasons": ["python.lint: fail (passed)"]}


def test_promotion_on_fail_fast_failure(app: Path, monkeypatch) -> None:
    _capture(monkeypatch, [_ok("lint"), _fail("test")])
    payload = _run(app)
    assert payload["gate"] == "test"
    assert payload["promotion"]["outcome"] == "block"
    assert payload["promotion"]["blocking_gates"] == ["python.test"]


def test_promotion_on_full_failure(app: Path, monkeypatch) -> None:
    _capture(monkeypatch, [_fail("acme")])
    payload = _run(app, fail_fast=False)
    assert payload["promotion"]["blocking_gates"] == ["python.acme"]


def test_promotion_on_unsupported_stack(app: Path, tmp_path: Path, monkeypatch) -> None:
    empty = tmp_path / "empty"
    empty.mkdir()
    payload = _run(empty)
    assert payload["promotion"]["outcome"] == "block"
    assert payload["promotion"]["reasons"]


def test_promotion_on_error(app: Path, monkeypatch) -> None:
    def boom(*a: object, **k: object) -> list[GateResult]:
        raise RuntimeError("kaput")

    monkeypatch.setattr(server, "run_suite_on_dir", boom)
    payload = _run(app)
    assert "error" in payload
    assert payload["promotion"]["outcome"] == "block"


def test_promotion_on_unknown_language(app: Path) -> None:
    payload = json.loads(server.gate_run_on_dir(str(app), "cobol", str(app)))
    assert payload["promotion"]["outcome"] == "block"


def test_promotion_on_xdist_config_error(app: Path, monkeypatch) -> None:
    _capture(monkeypatch)
    (app / ".weland" / "config.toml").write_text("test_workers = 4\n")
    monkeypatch.setattr(server.python_gates, "xdist_available", lambda: False)
    payload = _run(app)
    assert payload["gates"][0]["errors"][0]["code"] == "CONFIG_ERROR"
    assert payload["gates"][0]["errors"][0]["file"] == str(app.resolve() / ".weland" / "config.toml")
    assert payload["promotion"]["outcome"] == "block"


# FR-8 — a scoped run blocks


def test_changed_files_skip_blocks_naming_the_gate(app: Path, monkeypatch) -> None:
    skipped = GateResult(gate="lint", passed=True, errors=[], duration_ms=0, skipped=True,
                         skip_reason="no change in scope")
    _capture(monkeypatch, [skipped, _ok("test")])
    payload = _run(app, changed_files=["README.md"])
    assert payload["promotion"]["outcome"] == "block"
    assert payload["promotion"]["blocking_gates"] == ["python.lint"]


# FR-9 — policy-aware fail-fast


def test_warn_policy_passes_the_predicate_to_the_suite(app: Path, monkeypatch) -> None:
    calls = _capture(monkeypatch, [_fail("lint"), _ok("test"), _ok("coverage")])
    (app / STD).write_text(_gates('[policy]\npython.lint.on_block = "warn"'))
    payload = _run(app)
    blocking = calls[0]["blocking"]
    assert blocking(_fail("lint")) is False and blocking(_fail("test")) is True
    assert payload["passed"] is False
    assert [g["gate"] for g in payload["gates"]] == ["lint", "test", "coverage"]
    assert payload["promotion"]["outcome"] == "promote"


def test_default_policy_does_not_forward_a_predicate(app: Path, monkeypatch) -> None:
    calls = _capture(monkeypatch)
    _run(app)
    assert "blocking" not in calls[0]


def test_warn_failure_then_blocking_failure_returns_the_blocking_gate(app: Path, monkeypatch) -> None:
    _capture(monkeypatch, [_fail("lint"), _fail("test")])
    (app / STD).write_text(_gates('[policy]\npython.lint.on_block = "warn"'))
    payload = _run(app)
    assert payload["gate"] == "test"
    assert payload["promotion"]["blocking_gates"] == ["python.test"]


def test_polyglot_warn_failure_still_runs_the_next_stack(app: Path, monkeypatch) -> None:
    (app / "package.json").write_text("{}")
    calls = _capture(monkeypatch, [_fail("lint")])
    (app / STD).write_text(_gates('[policy]\npython.lint.on_block = "warn"\n'
                                  'typescript.lint.on_block = "warn"'))
    _run(app)
    assert [c["stack"] for c in calls] == ["python", "typescript"]


# NFR-1 — a configuration-free main checkout gets the old payload plus promotion


def test_config_free_payload_is_unchanged_plus_promotion(app: Path, monkeypatch) -> None:
    _capture(monkeypatch)
    payload = _run(app)
    promotion = payload.pop("promotion")
    assert payload == {"passed": True, "language": "python"}
    assert promotion["outcome"] == "promote"


# Acceptance — a real run: the worktree's `python.test = "true"` does not hide a failing test


def test_real_run_worktree_test_override_cannot_hide_a_failure(app: Path, wt: Path) -> None:
    (wt / "tests").mkdir()
    (wt / "tests" / "test_x.py").write_text("def test_x():\n    assert False\n")
    (wt / STD).write_text(_gates('python.test = "true"'))
    (wt.parent / ".git").unlink()
    proc = subprocess.run([sys.executable, "-m", "pytest", "--version"], capture_output=True)
    if proc.returncode != 0:
        pytest.skip("pytest not importable in the gate interpreter")
    payload = _run(wt, fail_fast=False)
    test = next(g for g in payload["gates"] if g["gate"] == "test")
    assert test["passed"] is False
    assert payload["promotion"]["outcome"] == "block"


def test_anchor_failure_is_a_config_error_with_promotion(app: Path, monkeypatch) -> None:
    def broken() -> tr.Anchor:
        raise tr.TrustError("git timed out")

    monkeypatch.setattr(server, "_anchor", broken)
    payload = _run(app)
    assert payload["gates"][0]["errors"][0]["code"] == "CONFIG_ERROR"
    assert payload["promotion"]["outcome"] == "block"
