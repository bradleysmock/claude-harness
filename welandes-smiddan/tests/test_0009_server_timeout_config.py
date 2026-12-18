"""Server-handler config detection (FR-7): gate_run_on_dir loads .weland/config.toml
from the target directory and forwards the loaded GateTimeoutConfig (or None when
absent) to the suite runner. Weland ships no gate_run tool, so its tests are dropped.
"""
from __future__ import annotations

from gates import GateTimeoutConfig
from lib import server
from lib.models import GateResult


def _passing():
    return [GateResult(gate="lint", passed=True, errors=[], duration_ms=1)]


def test_gate_run_on_dir_loads_config_from_directory(monkeypatch, tmp_path):
    (tmp_path / ".weland").mkdir()
    (tmp_path / ".weland" / "config.toml").write_text("test_timeout_seconds = 30\n", encoding="utf-8")
    captured = {}

    def fake_suite(stack, directory, fail_fast=True, config=None, **kwargs):
        captured["config"] = config
        return _passing()

    monkeypatch.setattr(server, "run_suite_on_dir", fake_suite)
    server.gate_run_on_dir(str(tmp_path), "python", str(tmp_path))
    assert isinstance(captured["config"], GateTimeoutConfig)
    assert captured["config"].test_timeout_seconds == 30


def test_gate_run_on_dir_absent_config_is_none(monkeypatch, tmp_path):
    captured = {}

    def fake_suite(stack, directory, fail_fast=True, config=None, **kwargs):
        captured["config"] = config
        return _passing()

    monkeypatch.setattr(server, "run_suite_on_dir", fake_suite)
    server.gate_run_on_dir(str(tmp_path), "python", str(tmp_path))
    assert captured["config"] is None
