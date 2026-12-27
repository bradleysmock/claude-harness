"""Ticket 0104 FR-7/FR-8: stamps record the engine version; old ones fail."""
from __future__ import annotations

import json
from pathlib import Path

import pytest
from test_0099_gate_stamp import _top, make_repo

from lib import gate_stamp


@pytest.fixture
def app(tmp_path: Path) -> Path:
    return make_repo(tmp_path / "r")


def _stamp(app: Path, **changes: object) -> None:
    gate_stamp.record(app, app, gate_stamp.digest(_top(app)), "promote", [])
    path = gate_stamp.stamp_path(app)
    assert path is not None
    body = json.loads(path.read_text())
    for key, value in changes.items():
        if value is None:
            body.pop(key)
        else:
            body[key] = value
    path.write_text(json.dumps(body))


def test_record_writes_the_engine_version(app: Path) -> None:
    gate_stamp.record(app, app, gate_stamp.digest(_top(app)), "promote", [])
    stamp = gate_stamp.read(app)
    assert stamp is not None
    plugin = json.loads(gate_stamp.PLUGIN_JSON.read_text())
    assert stamp["engine"] == plugin["version"]
    have, minimum = gate_stamp.version_key(plugin["version"]), gate_stamp.version_key(gate_stamp.MIN_STAMP_ENGINE)
    assert have is not None and minimum is not None and have >= minimum
    assert gate_stamp.check(app, app).ok


@pytest.mark.parametrize("engine", [None, 7, "1.14", "1.14.x", "v1.14.0", "1.14.0.1"])
def test_a_missing_or_malformed_engine_fails(app: Path, engine: object) -> None:
    _stamp(app, engine=engine)
    verdict = gate_stamp.check(app, app)
    assert (verdict.ok, verdict.reason) == (False, "stamp has no valid engine version")


def test_an_engine_older_than_the_minimum_fails(app: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(gate_stamp, "MIN_STAMP_ENGINE", "2.0.0")
    _stamp(app, engine="1.99.99")
    verdict = gate_stamp.check(app, app)
    assert not verdict.ok
    assert verdict.reason.startswith("stamped by engine 1.99.99, older than the minimum 2.0.0")
    assert "restart the MCP server" in verdict.reason


@pytest.mark.parametrize("engine", ["2.0.0", "2.0.1", "10.0.0"])
def test_an_engine_at_or_above_the_minimum_passes(
        app: Path, monkeypatch: pytest.MonkeyPatch, engine: str) -> None:
    monkeypatch.setattr(gate_stamp, "MIN_STAMP_ENGINE", "2.0.0")
    _stamp(app, engine=engine)
    assert gate_stamp.check(app, app).ok


def test_the_checkers_own_version_plays_no_part(app: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _stamp(app, engine=gate_stamp.MIN_STAMP_ENGINE)
    monkeypatch.setattr(gate_stamp, "engine_version", lambda: ("99.0.0", ""))
    assert gate_stamp.check(app, app).ok


def test_an_unreadable_plugin_manifest_stamps_nothing(
        app: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    bad = tmp_path / "plugin.json"
    bad.write_text('{"version": "one"}')
    monkeypatch.setattr(gate_stamp, "PLUGIN_JSON", bad)
    gate_stamp.engine_version.cache_clear()
    try:
        why = gate_stamp.record(app, app, gate_stamp.digest(_top(app)), "promote", [])
        assert why is not None and "has no valid version" in why
        assert gate_stamp.read(app) is None
        bad.unlink()
        gate_stamp.engine_version.cache_clear()
        assert "cannot read the engine version" in gate_stamp.engine_version()[1]
    finally:
        gate_stamp.engine_version.cache_clear()
