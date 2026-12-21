"""Locking, durability, budget and the lead CLI (ticket 0100, FR-12, FR-14). Weland-owned."""

from __future__ import annotations

import fcntl
import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any

import pytest
from ledger_support import CHECKS, finding, ledger_path, new_run, settled, slice_of

from lib import ledger as L

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
CLI = PLUGIN_ROOT / "lib" / "ledger.py"


def hold_lock(root: Path, *, exclusive: bool) -> int:
    fd = os.open(ledger_path(root).with_name("ledger.lock"), os.O_RDWR)
    fcntl.flock(fd, fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH)
    return fd


# --------------------------------------------------------------------------- FR-12 locking


def test_writer_waits_then_fails_busy(tmp_path: Path) -> None:
    led, _ = new_run(tmp_path, lock_timeout=0.2)
    fd = hold_lock(tmp_path, exclusive=False)
    try:
        start = time.monotonic()
        with pytest.raises(L.LedgerError) as err:
            finding(led)
        assert err.value.code == "BUSY"
        assert 0.15 < time.monotonic() - start < 2
        led.read()  # shared with shared is fine
    finally:
        os.close(fd)
    finding(led)


def test_reader_waits_for_a_writer(tmp_path: Path) -> None:
    led, _ = new_run(tmp_path, lock_timeout=0.3)
    fd = hold_lock(tmp_path, exclusive=True)
    try:
        start = time.monotonic()
        with pytest.raises(L.LedgerError) as err:
            led.read()
        assert err.value.code == "BUSY"
        assert time.monotonic() - start >= 0.25
    finally:
        os.close(fd)


def test_two_threads_in_one_process_second_is_busy(tmp_path: Path) -> None:
    started, release = threading.Event(), threading.Event()
    led, _ = new_run(tmp_path)

    def slow(fd: int, payload: bytes) -> None:
        started.set()
        release.wait(10)
        L._write_all(fd, payload)

    slow_led = L.Ledger(tmp_path, "r1", _write=slow)
    first = threading.Thread(target=finding, args=(slow_led,))
    first.start()
    try:
        assert started.wait(10)
        with pytest.raises(L.LedgerError) as err:
            finding(L.Ledger(tmp_path, "r1", lock_timeout=0.2))
        assert err.value.code == "BUSY"
    finally:
        release.set()
        first.join()
    assert sorted(led.read().findings) == ["F1"]


def test_a_lock_released_before_the_deadline_is_taken(tmp_path: Path) -> None:
    led, _ = new_run(tmp_path, lock_timeout=5)
    fd = hold_lock(tmp_path, exclusive=True)
    threading.Timer(0.2, os.close, [fd]).start()
    assert finding(led) == "F1"


def test_contended_writers_and_a_reader_keep_the_chain(tmp_path: Path) -> None:
    """Eight barrier-started writers mix adds with cascading corrections while a
    reader loops; the chain stays valid, cascades contiguous and ids unique."""
    led, _ = new_run(tmp_path)
    seeds = [finding(led) for _ in range(8)]
    for fid in seeds:
        slice_of(led, [settled(led, [fid])])
    barrier = threading.Barrier(9)
    errors: list[BaseException] = []
    done = threading.Event()

    def writer(n: int) -> None:
        mine = L.Ledger(tmp_path, "r1", lock_timeout=60)
        lane = ("research", "build")[n % 2]
        try:
            barrier.wait()
            for k in range(6):
                if k % 2:
                    mine.append(lane, "finding.correct", {"id": seeds[n], "claim": f"c{n}.{k}"})
                else:
                    finding(mine, actor=lane)
        except BaseException as exc:  # noqa: BLE001  # collected and asserted by the main thread
            errors.append(exc)

    def reader() -> None:
        mine = L.Ledger(tmp_path, "r1", lock_timeout=60)
        barrier.wait()
        try:
            while not done.is_set():
                mine.read()
        except BaseException as exc:  # noqa: BLE001  # collected and asserted by the main thread
            errors.append(exc)

    writers = [threading.Thread(target=writer, args=(n,)) for n in range(8)]
    watcher = threading.Thread(target=reader)
    for th in (*writers, watcher):
        th.start()
    for th in writers:
        th.join()
    done.set()
    watcher.join()
    assert errors == []
    lines = [json.loads(x) for x in ledger_path(tmp_path).read_text().splitlines()]
    state = L.load(ledger_path(tmp_path).read_bytes())  # chain, hashes and every cascade re-derived
    assert len(state.findings) == 8 + 8 * 3
    op_ids = [ln["id"] for ln in lines if ln["op"] == "finding.add"]
    assert len(op_ids) == len(set(op_ids))
    for i, ln in enumerate(lines):
        if ln["cause"] is not None:
            assert lines[i - 1]["cause"] == ln["cause"] or lines[i - 1]["seq"] == ln["cause"]
    assert all(state.decisions[d].state == "stale" for d in state.decisions)


def test_failed_write_truncates_back(tmp_path: Path) -> None:
    led, _ = new_run(tmp_path)
    f1 = finding(led)
    slice_of(led, [settled(led, [f1])])
    before = ledger_path(tmp_path).read_bytes()

    def torn(fd: int, payload: bytes) -> None:
        os.write(fd, payload[: len(payload) // 2])
        raise OSError(28, "No space left on device")

    led._write = torn
    with pytest.raises(L.LedgerError) as err:
        led.append("research", "finding.correct", {"id": f1, "claim": "z"})
    assert (err.value.code, err.value.detail) == ("INVALID", "ledger I/O error (ENOSPC)")
    assert str(tmp_path) not in err.value.detail
    assert ledger_path(tmp_path).read_bytes() == before
    led._write = L._write_all
    led.append("research", "finding.correct", {"id": f1, "claim": "z"})


# --------------------------------------------------------------------------- FR-12 budget


def _budget_run(tmp_path: Path, max_entries: int, lane_reserve: int) -> L.Ledger:
    (tmp_path / ".weland").mkdir()
    (tmp_path / ".weland" / "config.toml").write_text(
        f"[ledger]\nmax_entries = {max_entries}\nlane_reserve = {lane_reserve}\n")
    return new_run(tmp_path)[0]


def test_lane_budget_leaves_the_reserve_for_lead_and_python(tmp_path: Path) -> None:
    led = _budget_run(tmp_path, 4, 2)  # genesis + 1 lane line, then lead/python up to 4
    f1 = finding(led)
    with pytest.raises(L.LedgerError) as err:
        finding(led)
    assert (err.value.code, err.value.rule) == ("REFUSED", "lane_reserve")
    led.append("lead", "finding.correct", {"id": f1, "claim": "lead"})
    L.record_check_result(tmp_path, "r1", "C1", True)
    with pytest.raises(L.LedgerError) as err:
        L.record_check_result(tmp_path, "r1", "C1", False)
    assert err.value.rule == "max_entries"


def test_budget_counts_the_cascade(tmp_path: Path) -> None:
    led = _budget_run(tmp_path, 7, 1)
    f1 = finding(led)                                  # 2
    d1 = settled(led, [f1])                            # 4
    slice_of(led, [d1])                                # 5
    with pytest.raises(L.LedgerError) as err:          # correct + 2 stale = 8 > 6
        led.append("research", "finding.correct", {"id": f1, "claim": "z"})
    assert err.value.rule == "lane_reserve"
    with pytest.raises(L.LedgerError) as err:          # 8 > 7, even for the lead
        led.append("lead", "finding.correct", {"id": f1, "claim": "z"})
    assert err.value.rule == "max_entries"
    led.append("lead", "finding.add", {"claim": "c", "confidence": "low", "source": {"kind": "doc", "ref": "r"}})


def test_slice_gate_within_budget_is_refused_past_it(tmp_path: Path) -> None:
    led = _budget_run(tmp_path, 5, 0)
    s1 = slice_of(led, [settled(led, [finding(led)])])   # 5 lines
    with pytest.raises(L.LedgerError) as err:
        L.record_slice_gate(tmp_path, "r1", s1, True, "ok")
    assert err.value.rule == "max_entries"


# --------------------------------------------------------------------------- FR-14 CLI


def cli(root: Path, *args: str) -> tuple[int, dict[str, Any]]:
    result = subprocess.run([sys.executable, str(CLI), *args, "--project-root", str(root), "--run", "r1"],
                            capture_output=True, text=True, check=False, timeout=60)
    try:
        payload = json.loads(result.stdout) if result.stdout.strip() else {}
    except json.JSONDecodeError:
        payload = {"raw": result.stdout}
    return result.returncode, payload


def test_cli_init_show_and_lead_ops(tmp_path: Path) -> None:
    code, out = cli(tmp_path, "init", "--data", json.dumps({"checks": CHECKS}))
    assert code == 0
    assert set(out["tokens"]) == {"research", "design", "build"}
    assert out["checks"] == [{"id": "C1", "covers": CHECKS[0]["covers"], "command": CHECKS[0]["command"]}]
    code, out = cli(tmp_path, "finding.add", "--data", json.dumps(
        {"claim": "c", "confidence": "low", "source": {"kind": "doc", "ref": "r"}}))
    assert (code, out["appended"]) == (0, [{"seq": 1, "id": "F1", "op": "finding.add"}])
    assert json.loads(ledger_path(tmp_path).read_text().splitlines()[1])["actor"] == "lead"
    code, out = cli(tmp_path, "show")
    assert code == 0
    assert out["checks"][0]["command"] == CHECKS[0]["command"]
    assert out["rejections_capped"] is False
    assert [e["id"] for e in out["entries"]] == ["C1", "F1"]


def test_cli_exit_codes(tmp_path: Path) -> None:
    assert cli(tmp_path, "show")[0] == 4
    assert cli(tmp_path, "init", "--data", "{bad")[0] == 2
    assert cli(tmp_path, "check.result", "--data", "{}")[0] == 2
    assert cli(tmp_path, "slice.gate")[0] == 2
    assert cli(tmp_path, "init", "--data", json.dumps({"checks": CHECKS}))[0] == 0
    code, out = cli(tmp_path, "decision.approve", "--data", json.dumps({"id": "D1"}))
    assert (code, out["error"]) == (4, "NOT_FOUND")
    code, out = cli(tmp_path, "finding.add", "--data", "{}")
    assert (code, out["error"]) == (1, "REFUSED")
    path = ledger_path(tmp_path)
    path.write_bytes(path.read_bytes()[:-1])
    assert cli(tmp_path, "show")[0] == 3
    path.write_bytes(path.read_bytes() + b"\n")
    fd = hold_lock(tmp_path, exclusive=True)
    try:
        code, out = cli(tmp_path, "show", "--lock-timeout", "0.1")
        assert (code, out["error"]) == (5, "BUSY")
    finally:
        os.close(fd)
    assert subprocess.run([sys.executable, str(CLI), "show", "--project-root", str(tmp_path), "--run", "../x"],
                          capture_output=True, check=False).returncode == 2


@pytest.mark.parametrize(("code", "status"), sorted(L.EXIT_CODES.items()))
def test_cli_maps_every_code_to_its_exit_status(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                                code: str, status: int, capsys: pytest.CaptureFixture[str]) -> None:
    """Lead ops are never ESCALATED, so the mapping is driven through a raising ledger."""
    def raising(self: L.Ledger, *args: object, **kwargs: object) -> L.Applied:
        raise L.LedgerError(code, "x")

    monkeypatch.setattr(L.Ledger, "append", raising)
    argv = ["finding.add", "--project-root", str(tmp_path), "--run", "r1", "--data", "{}"]
    assert L.main(argv) == status
    assert json.loads(capsys.readouterr().out)["error"] == code


def test_cli_lead_approve_and_veto(tmp_path: Path) -> None:
    led, _ = new_run(tmp_path)
    d1 = settled(led, [finding(led)])
    d2 = settled(led, [finding(led, claim="y")])
    code, out = cli(tmp_path, "decision.approve", "--data", json.dumps({"id": d1}))
    assert (code, out["appended"][0]["op"]) == (0, "decision.approve")
    code, out = cli(tmp_path, "decision.veto", "--data", json.dumps({"id": d2, "reason": "no"}))
    assert (code, out["appended"][0]["op"]) == (0, "decision.veto")
    state = led.read()
    assert (state.decisions[d1].state, state.decisions[d2].state) == ("approved", "overturned")


def test_cli_refuses_a_lone_surrogate(tmp_path: Path) -> None:
    new_run(tmp_path)
    code, out = cli(tmp_path, "finding.add", "--data",
                    '{"claim": "\\ud800", "confidence": "low", "source": {"kind": "doc", "ref": "r"}}')
    assert (code, out["error"], out["rule"]) == (1, "REFUSED", "schema")


@pytest.mark.parametrize("value", ["nan", "inf", "-1", "soon"])
def test_cli_lock_timeout_must_be_finite(tmp_path: Path, value: str) -> None:
    assert cli(tmp_path, "show", "--lock-timeout", value)[0] == 2


def test_cli_default_lock_timeout_is_ten_seconds(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[float] = []
    real = L.Ledger.read

    def spy(self: L.Ledger, *, deadline: float | None = None) -> L.State:
        seen.append(self.lock_timeout)
        return real(self, deadline=deadline)

    new_run(tmp_path)
    monkeypatch.setattr(L.Ledger, "read", spy)
    assert L.main(["show", "--project-root", str(tmp_path), "--run", "r1"]) == 0
    assert seen == [10.0]


def test_cli_file_errors_are_invalid_without_paths(tmp_path: Path) -> None:
    new_run(tmp_path)
    ledger_path(tmp_path).with_name("rejections.jsonl").mkdir()  # show's summary read fails: EISDIR
    code, out = cli(tmp_path, "show")
    assert (code, out) == (2, {"error": "INVALID", "detail": "ledger I/O error (EISDIR)"})


def test_a_close_error_after_a_commit_is_not_reported(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                                      caplog: pytest.LogCaptureFixture) -> None:
    led, _ = new_run(tmp_path)
    appending: set[int] = set()
    real_open, real_close = L._open, os.close

    def tracking_open(path: Path, flags: int, mode: int = 0o644) -> int:
        fd = real_open(path, flags, mode)
        if flags & os.O_APPEND and path.name == "ledger.jsonl":
            appending.add(fd)
        return fd

    failed: list[int] = []

    def failing_close(fd: int) -> None:
        real_close(fd)
        if fd in appending:
            appending.discard(fd)
            failed.append(fd)
            raise OSError(5, "Input/output error")

    monkeypatch.setattr(L, "_open", tracking_open)
    monkeypatch.setattr(L.os, "close", failing_close)
    applied = led.append("research", "finding.add",
                         {"claim": "c", "confidence": "low", "source": {"kind": "doc", "ref": "r"}})
    monkeypatch.undo()
    assert len(failed) == 1  # the injected close failure did fire
    assert any(r.levelname == "WARNING" and "run r1 committed" in r.getMessage() for r in caplog.records)
    assert applied.lines[0].id == "F1"
    assert sorted(led.read().findings) == ["F1"]


def test_a_close_error_after_a_failed_size_check_keeps_its_error(tmp_path: Path,
                                                                  monkeypatch: pytest.MonkeyPatch,
                                                                  caplog: pytest.LogCaptureFixture) -> None:
    led, _ = new_run(tmp_path)
    before = ledger_path(tmp_path).read_bytes()
    appending: set[int] = set()
    real_open, real_close, real_fstat = L._open, os.close, os.fstat

    def tracking_open(path: Path, flags: int, mode: int = 0o644) -> int:
        fd = real_open(path, flags, mode)
        if flags & os.O_APPEND:
            appending.add(fd)
        return fd

    def failing_fstat(fd: int) -> os.stat_result:
        if fd in appending:
            raise OSError(5, "Input/output error")
        return real_fstat(fd)

    def failing_close(fd: int) -> None:
        real_close(fd)
        if fd in appending:
            appending.discard(fd)
            raise OSError(9, "Bad file descriptor")

    monkeypatch.setattr(L, "_open", tracking_open)
    monkeypatch.setattr(L.os, "fstat", failing_fstat)
    monkeypatch.setattr(L.os, "close", failing_close)
    with pytest.raises(L.LedgerError) as err:
        finding(led)
    monkeypatch.undo()
    assert not appending  # the injected close failure did fire
    assert err.value.detail == "ledger I/O error (EIO)"  # the size check's, not the close's EBADF
    assert any(r.levelname == "WARNING" and "run r1 after a failed append" in r.getMessage() for r in caplog.records)
    assert ledger_path(tmp_path).read_bytes() == before


def test_a_close_error_after_a_failed_write_keeps_the_write_error(tmp_path: Path,
                                                                   monkeypatch: pytest.MonkeyPatch,
                                                                   caplog: pytest.LogCaptureFixture) -> None:
    led, _ = new_run(tmp_path)

    def full_disk(fd: int, payload: bytes) -> None:
        raise OSError(28, "No space left on device")

    led._write = full_disk
    appending: set[int] = set()
    failed: list[int] = []
    real_open, real_close = L._open, os.close

    def tracking_open(path: Path, flags: int, mode: int = 0o644) -> int:
        fd = real_open(path, flags, mode)
        if flags & os.O_APPEND:
            appending.add(fd)
        return fd

    def failing_close(fd: int) -> None:
        real_close(fd)
        if fd in appending:
            appending.discard(fd)
            failed.append(fd)
            raise OSError(5, "Input/output error")

    monkeypatch.setattr(L, "_open", tracking_open)
    monkeypatch.setattr(L.os, "close", failing_close)
    with pytest.raises(L.LedgerError) as err:
        finding(led)
    monkeypatch.undo()
    assert len(failed) == 1
    assert err.value.detail == "ledger I/O error (ENOSPC)"  # not the close's EIO
    assert any(r.levelname == "WARNING" and "run r1 after a failed append" in r.getMessage() for r in caplog.records)


@pytest.mark.parametrize("op", L.PYTHON_OPS)
def test_python_ops_are_not_reachable_from_the_cli(tmp_path: Path, op: str) -> None:
    new_run(tmp_path)
    before = ledger_path(tmp_path).read_bytes()
    assert cli(tmp_path, op, "--data", json.dumps({"id": "C1", "passed": True, "summary": "s"}))[0] == 2
    assert ledger_path(tmp_path).read_bytes() == before


def test_cli_show_counts_rejections_and_skips_a_torn_record(tmp_path: Path) -> None:
    import asyncio

    from lib import ledger_tools

    _, tokens = new_run(tmp_path)
    for tool, token in ((ledger_tools.ledger_build, tokens["build"]),
                        (ledger_tools.ledger_research, tokens["research"]),
                        (ledger_tools.ledger_research, "bad")):
        asyncio.run(tool(str(tmp_path), "r1", token, "finding.add", {}))
    with ledger_path(tmp_path).with_name("rejections.jsonl").open("ab") as fh:
        fh.write(b'{"tool": "ledger_build", "err')
    code, out = cli(tmp_path, "show")
    assert code == 0
    assert out["rejections"]["counts"] == {"build": {"REFUSED": 1},
                                           "research": {"REFUSED": 1, "FORBIDDEN_ACTOR": 1}}
    assert (out["rejections"]["records"], out["rejections"]["malformed"], out["rejections_capped"]) == (3, 1, False)
    assert out["untrusted"] == list(L.UNTRUSTED_FIELDS)
