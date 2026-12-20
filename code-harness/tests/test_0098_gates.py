"""Ticket 0098 FR-3/FR-5/FR-9 — gate-level wiring of the trusted directory and predicate."""
from __future__ import annotations

import json
from pathlib import Path

import gates
from gates import coverage, dep_audit
from gates.scheduler import GateScheduler
from lib.models import GateError, GateResult


def _ok(gate: str) -> GateResult:
    return GateResult(gate=gate, passed=True, errors=[], duration_ms=1)


def _fail(gate: str) -> GateResult:
    return GateResult(gate=gate, passed=False, errors=[GateError(
        message="boom", file=None, line=None, column=None, code="X", severity="error")],
        duration_ms=1)


def test_dep_audit_reads_harness_config_from_config_dir(tmp_path: Path) -> None:
    graded, trusted = tmp_path / "graded", tmp_path / "trusted"
    graded.mkdir()
    trusted.mkdir()
    (graded / "harness.config.json").write_text(json.dumps({"gates": {"skip": ["dep-audit"]}}))
    assert dep_audit.dep_audit_enabled(str(trusted)) is True
    (graded / "harness.config.json").write_text("{not json")
    result = dep_audit.run_dep_audit_gate(str(graded), config_dir=str(trusted))
    assert not any(f.advisory_id == "config" for f in result.findings)
    (trusted / "harness.config.json").write_text("{not json")
    result = dep_audit.run_dep_audit_gate(str(graded), config_dir=str(trusted))
    assert any(f.advisory_id == "config" for f in result.findings)


def test_coverage_thresholds_from_standards_sidecar_from_graded(tmp_path: Path, monkeypatch) -> None:
    seen: dict[str, Path] = {}

    def fake_active(standards: Path | str) -> Path | None:
        seen["sidecar"] = Path(standards)
        return None

    monkeypatch.setattr(coverage, "_active_ticket_dir", fake_active)
    trusted = tmp_path / "trusted" / ".tickets"
    trusted.mkdir(parents=True)
    graded = tmp_path / "graded"
    graded.mkdir()
    coverage.run_coverage_gate(
        str(graded), "python", str(trusted / "_standards.md"), "main",
        sidecar_standards=str(graded / ".tickets" / "_standards.md"))
    assert seen["sidecar"] == graded / ".tickets" / "_standards.md"


def test_coverage_runs_after_non_blocking_failure_only(monkeypatch) -> None:
    monkeypatch.setattr(coverage, "run_coverage_gate", lambda *a, **k: _ok("coverage"))

    def lenient(r: GateResult) -> bool:
        return not r.passed and r.gate != "lint"

    results = [_fail("lint"), _ok("test")]
    gates._append_coverage_gate(results, "python", "/p", "/s", "main", blocking=lenient)
    assert [r.gate for r in results] == ["lint", "test", "coverage"]
    results = [_fail("lint"), _fail("test")]
    gates._append_coverage_gate(results, "python", "/p", "/s", "main", blocking=lenient)
    assert [r.gate for r in results] == ["lint", "test"]
    results = [_fail("lint")]
    gates._append_coverage_gate(results, "python", "/p", "/s", "main")
    assert [r.gate for r in results] == ["lint"]


def test_scheduler_fail_fast_continues_past_non_blocking_failure() -> None:
    fns = {"lint": lambda d: _fail("lint"), "test": lambda d: _ok("test"),
           "security": lambda d: _fail("security")}
    sched = GateScheduler(["lint", "test", "security"], {}, fns, max_workers=1, fail_fast=True,
                          blocking=lambda r: not r.passed and r.gate != "lint")
    assert [r.gate for r in sched.run("/d")] == ["lint", "test", "security"]
    sched = GateScheduler(["lint", "test", "security"], {}, fns, max_workers=1, fail_fast=True)
    assert [r.gate for r in sched.run("/d")] == ["lint"]


def test_prerequisite_warn_still_blocks_dependents() -> None:
    fns = {"type_check": lambda d: _fail("type_check"), "test": lambda d: _ok("test")}
    sched = GateScheduler(["type_check", "test"], {"test": ["type_check"]}, fns, max_workers=1,
                          fail_fast=True, blocking=lambda r: not r.passed and r.gate != "type_check")
    results = sched.run("/d")
    assert [(r.gate, r.passed, r.skipped) for r in results] == [
        ("type_check", False, False), ("test", False, False)]


def test_run_suite_on_dir_forwards_predicate_to_language_suite(monkeypatch, tmp_path: Path) -> None:
    captured: dict[str, object] = {}

    def fake_suite(directory: str, fail_fast: bool = True, config: object = None, **kw: object):
        captured.update(kw)
        return [_fail("lint"), _ok("test")]

    monkeypatch.setattr("gates.python.run_python_suite_on_dir", fake_suite)
    monkeypatch.setattr("gates.secrets.run_secrets_gate", lambda d: _ok("secrets"))
    monkeypatch.setattr("gates.frozen_net.run_frozen_net_gate", lambda d: None)
    monkeypatch.setattr("gates.dep_audit.dep_audit_enabled", lambda d: False)
    monkeypatch.setattr(gates, "_append_sast_gate", lambda results, d: None)

    def pred(r: GateResult) -> bool:
        return not r.passed and r.gate != "lint"

    results = gates.run_suite_on_dir("python", str(tmp_path), fail_fast=True, blocking=pred)
    assert captured["blocking"] is pred
    assert [r.gate for r in results] == ["secrets", "lint", "test"]


def test_run_suite_on_dir_reads_dep_audit_switch_and_sidecar_via_config_dir(monkeypatch, tmp_path: Path) -> None:
    graded, trusted = tmp_path / "graded", tmp_path / "trusted"
    graded.mkdir()
    trusted.mkdir()
    (graded / "harness.config.json").write_text(json.dumps({"gates": {"skip": ["dep-audit"]}}))
    seen: dict[str, object] = {}
    monkeypatch.setattr("gates.python.run_python_suite_on_dir", lambda d, **kw: [_ok("test")])
    monkeypatch.setattr("gates.secrets.run_secrets_gate", lambda d: _ok("secrets"))
    monkeypatch.setattr("gates.frozen_net.run_frozen_net_gate", lambda d: None)
    monkeypatch.setattr(gates, "_append_sast_gate", lambda results, d: None)
    monkeypatch.setattr(gates, "_dep_audit_model_result",
                        lambda d, c=None: seen.setdefault("dep", (d, c)) and _ok("dep-audit"))

    def fake_cov(directory: str, language: str, standards_path: str, base_ref: str, **kw: object) -> GateResult:
        seen["cov"] = (standards_path, kw.get("sidecar_standards"))
        return _ok("coverage")

    monkeypatch.setattr(coverage, "run_coverage_gate", fake_cov)
    std = str(trusted / ".tickets" / "_standards.md")
    results = gates.run_suite_on_dir("python", str(graded), standards_path=std, config_dir=str(trusted))
    assert [r.gate for r in results] == ["secrets", "test", "coverage", "dep-audit"]
    assert seen["dep"] == (str(graded), str(trusted))
    assert seen["cov"] == (std, str(graded / ".tickets" / "_standards.md"))


def test_scheduler_latches_on_a_blocking_prerequisite_skip() -> None:
    ran: list[str] = []

    def gate(name: str, passed: bool):
        def fn(d: str) -> GateResult:
            ran.append(name)
            return _ok(name) if passed else _fail(name)
        return fn

    fns = {"type_check": gate("type_check", False), "test": gate("test", True),
           "security": gate("security", True)}
    sched = GateScheduler(["type_check", "test", "security"], {"test": ["type_check"]}, fns,
                          max_workers=1, fail_fast=True,
                          blocking=lambda r: not r.passed and r.gate != "type_check")
    results = sched.run("/d")
    assert [r.gate for r in results] == ["type_check", "test"]
    assert ran == ["type_check"]
