"""Ticket 0077 — end-to-end wiring: server.py CONFIG_ERROR shape, and
run_suite_on_dir appending an external gate's result (FR-5/FR-6)."""
from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import pytest

from gates import run_suite_on_dir
from gates.external import ExternalGateSpec
from lib import server
from lib.models import GateResult


def _init_python_project(tmp_path: Path) -> Path:
    (tmp_path / "pyproject.toml").write_text("[project]\nname = \"x\"\n", encoding="utf-8")
    (tmp_path / "a.py").write_text("x: int = 1\n", encoding="utf-8")
    return tmp_path


def test_malformed_external_gates_entry_produces_config_error_shape(tmp_path: Path):
    project = _init_python_project(tmp_path)
    tickets_dir = project / ".tickets"
    tickets_dir.mkdir()
    (tickets_dir / "_standards.md").write_text(
        '```gates\n[external_gates]\n'
        'test = { command = "snyk test" }\n'  # collides with built-in "test"
        '```\n',
        encoding="utf-8",
    )
    response = json.loads(
        server.gate_run_on_dir(str(project), "python", str(project), fail_fast=False)
    )
    assert response["passed"] is False
    assert response["gates"][0]["gate"] == "config"
    assert response["gates"][0]["errors"][0]["code"] == "CONFIG_ERROR"


def test_fixture_sarif_script_appears_in_results(tmp_path: Path):
    project = _init_python_project(tmp_path)
    script = project / "fake_scanner.py"
    payload = json.dumps({
        "version": "2.1.0",
        "runs": [{"results": [{
            "ruleId": "R1", "level": "error", "message": {"text": "planted finding"},
            "locations": [],
        }]}],
    })
    script.write_text(f"print({payload!r})\n", encoding="utf-8")
    spec = ExternalGateSpec(
        name="fakescan", command=[sys.executable, str(script)],
        scope=None, timeout_seconds=10,
    )
    results = run_suite_on_dir("python", str(project), fail_fast=False, external_gates=[spec])
    by_gate = {r.gate: r for r in results}
    assert "fakescan" in by_gate
    assert by_gate["fakescan"].passed is False
    assert by_gate["fakescan"].errors[0].message == "planted finding"


def test_scope_mismatched_external_gate_is_skipped(tmp_path: Path):
    project = _init_python_project(tmp_path)
    spec = ExternalGateSpec(
        name="tsonly", command=[sys.executable, "-c", "print('should not run')"],
        scope="*.ts", timeout_seconds=10,
    )
    results = run_suite_on_dir(
        "python", str(project), fail_fast=False, external_gates=[spec], changed_files=["a.py"],
    )
    by_gate = {r.gate: r for r in results}
    assert by_gate["tsonly"].skipped is True
    assert by_gate["tsonly"].passed is True


def test_external_gate_tool_error_never_degraded_to_pass(tmp_path: Path):
    project = _init_python_project(tmp_path)
    spec = ExternalGateSpec(
        name="broken", command=["definitely-not-a-real-binary-xyz"],
        scope=None, timeout_seconds=10,
    )
    results = run_suite_on_dir("python", str(project), fail_fast=False, external_gates=[spec])
    by_gate = {r.gate: r for r in results}
    assert by_gate["broken"].passed is False
    assert by_gate["broken"].errors[0].code == "TOOL_ERROR"


def _sentinel(name: str) -> GateResult:
    return GateResult(gate=name, passed=True, errors=[], duration_ms=0)


@pytest.fixture
def stubbed_phases(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Every phase of ``run_suite_on_dir`` replaced by a passing sentinel, each
    patched where the function looks it up, and no subprocess allowed."""
    import subprocess

    import gates
    from gates import dep_audit, external, frozen_net, secrets

    def no_subprocess(*_a, **_k):
        raise AssertionError("the stubbed suite must start no subprocess")
    monkeypatch.setattr(subprocess, "run", no_subprocess)
    monkeypatch.setattr(subprocess, "Popen", no_subprocess)
    monkeypatch.setattr(secrets, "run_secrets_gate", lambda _d: _sentinel("secrets"))
    monkeypatch.setattr(frozen_net, "run_frozen_net_gate", lambda _d: _sentinel("frozen_net"))
    # A new list each call: run_suite_on_dir prepends to it in place.
    monkeypatch.setattr(gates, "_language_suite_on_dir",
                        lambda *_a, **_k: [_sentinel("lint"), _sentinel("test")])
    monkeypatch.setattr(gates, "_append_coverage_gate",
                        lambda results, *_a, **_k: results.append(_sentinel("coverage")))
    monkeypatch.setattr(dep_audit, "dep_audit_enabled", lambda _d: True)
    monkeypatch.setattr(gates, "_dep_audit_model_result", lambda *_a: _sentinel("dep_audit"))
    monkeypatch.setattr(gates, "_append_sast_gate",
                        lambda results, _d: results.append(_sentinel("sast")))

    def never(*_a, **_k):
        raise AssertionError("run_external_gate ran with no external gates")
    monkeypatch.setattr(external, "run_external_gate", never)
    return ["secrets", "frozen_net", "lint", "test", "coverage", "dep_audit", "sast"]


def test_no_external_gates_block_is_byte_identical(tmp_path: Path, stubbed_phases: list[str]):
    """With no external gates, the suite is exactly the other phases, in order."""
    expected = [_sentinel(name).to_dict() for name in stubbed_phases]
    variants: list[dict[str, Any]] = [{}, {"external_gates": None}, {"external_gates": []}]
    for kwargs in variants:
        results = run_suite_on_dir("python", str(tmp_path), **kwargs)
        assert [r.to_dict() for r in results] == expected, kwargs


def test_an_in_scope_external_gate_reaches_the_runner(
        tmp_path: Path, stubbed_phases: list[str], monkeypatch: pytest.MonkeyPatch):
    """The control: the patched runner is the one the suite calls, so the test
    above cannot pass merely because the patch missed."""
    from gates import external
    monkeypatch.setattr(external, "run_external_gate", lambda spec, _d: _sentinel(spec.name))
    spec = ExternalGateSpec(name="fakescan", command=["unused"], scope=None, timeout_seconds=10)
    results = run_suite_on_dir("python", str(tmp_path), external_gates=[spec])
    assert [r.gate for r in results] == [*stubbed_phases, "fakescan"]
