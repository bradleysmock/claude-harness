"""The ledger's MCP tools, lane tokens and rejection log (ticket 0100, FR-12, FR-13, FR-17, FR-18). Weland-owned."""

from __future__ import annotations

import asyncio
import fcntl
import inspect
import json
import os
import threading
import time
from pathlib import Path
from typing import Any

import pytest
from ledger_support import ledger_path, new_run

from lib import ledger as L
from lib import ledger_tools as T

#: Built at run time: a literal in source breaks tools that report string values.
LONE_SURROGATE = chr(0xD800)

ADD = {"claim": "x is y", "source": {"kind": "file", "ref": "a.py:1"}, "confidence": "high"}


def call(tool: Any, *args: Any, **kwargs: Any) -> dict[str, Any]:
    result: dict[str, Any] = json.loads(asyncio.run(tool(*args, **kwargs)))
    return result


def run(tmp_path: Path) -> dict[str, str]:
    return new_run(tmp_path)[1]


def rejections(tmp_path: Path) -> list[dict[str, Any]]:
    path = ledger_path(tmp_path).with_name("rejections.jsonl")
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text().splitlines()]


# --------------------------------------------------------------------------- FR-13


def test_tools_are_async() -> None:
    for name in ("ledger_research", "ledger_design", "ledger_build", "ledger_read"):
        assert inspect.iscoroutinefunction(getattr(T, name))


def test_exit_scenario_through_the_tools(tmp_path: Path) -> None:
    tokens = run(tmp_path)
    root = str(tmp_path)
    out = call(T.ledger_research, root, "r1", tokens["research"], "finding.add", ADD)
    assert out["ok"] is True
    assert out["appended"] == [{"seq": 1, "id": "F1", "op": "finding.add"}]
    assert out["head"]["seq"] == 1
    call(T.ledger_design, root, "r1", tokens["design"], "decision.propose", {
        "choice": "c", "alternatives": [], "depends_on": ["F1"], "assumptions": [], "reversibility": "easy"})
    call(T.ledger_design, root, "r1", tokens["design"], "decision.settle", {"id": "D1"})
    call(T.ledger_build, root, "r1", tokens["build"], "slice.add", {"implements": ["D1"], "files": ["a.py"]})
    out = call(T.ledger_build, root, "r1", tokens["build"], "finding.correct", {"id": "F1", "claim": "z"})
    assert [a["op"] for a in out["appended"]] == ["finding.correct", "stale", "stale"]
    view = call(T.ledger_read, root, "r1", tokens["design"], kind="decision")
    assert [(e["id"], e["state"]) for e in view["entries"]] == [("D1", "stale")]
    assert set(view) >= {"run_id", "max_flips", "max_entries", "head", "entries", "open_escalations",
                         "untrusted", "next_since_seq", "rejections_capped"}
    assert "claim" in view["untrusted"]


def test_actor_is_fixed_by_the_tool(tmp_path: Path) -> None:
    tokens = run(tmp_path)
    out = call(T.ledger_design, str(tmp_path), "r1", tokens["design"], "finding.add", ADD)
    assert (out["error"], out["rule"]) == ("REFUSED", "actor")
    assert set(out) == {"error", "detail", "rule"}


@pytest.mark.parametrize("lane", ["research", "design", "build"])
@pytest.mark.parametrize("op", ["check.result", "slice.gate", "decision.approve", "stale"])
def test_lane_tools_cannot_run_python_or_lead_ops(tmp_path: Path, lane: str, op: str) -> None:
    tokens = run(tmp_path)
    out = call(getattr(T, f"ledger_{lane}"), str(tmp_path), "r1", tokens[lane], op,
               {"id": "C1", "passed": True, "summary": "s"})
    assert (out["error"], out["rule"]) == ("REFUSED", "op" if op == "stale" else "actor")


def test_escalated_through_a_tool(tmp_path: Path) -> None:
    (tmp_path / ".weland").mkdir()
    (tmp_path / ".weland" / "config.toml").write_text("[ledger]\nmax_corrections = 0\n")
    tokens = run(tmp_path)
    root = str(tmp_path)
    call(T.ledger_research, root, "r1", tokens["research"], "finding.add", ADD)
    call(T.ledger_research, root, "r1", tokens["research"], "finding.correct", {"id": "F1", "claim": "z"})
    out = call(T.ledger_research, root, "r1", tokens["research"], "finding.correct", {"id": "F1", "claim": "y"})
    assert (out["error"], out["rule"]) == ("ESCALATED", "rule-5")
    assert call(T.ledger_read, root, "r1", tokens["design"])["open_escalations"] == ["E1"]


async def _through_server(name: str, args: dict[str, Any]) -> dict[str, Any]:
    from lib import server

    result = await server.mcp.call_tool(name, args)
    blocks: Any = result[0] if isinstance(result, tuple) else result
    payload: dict[str, Any] = json.loads(blocks[0].text)
    return payload


def test_lone_surrogates_over_mcp(tmp_path: Path) -> None:
    tokens = run(tmp_path)
    base = {"project_root": str(tmp_path), "run_id": "r1", "op": "finding.add"}
    out = asyncio.run(_through_server("ledger_research", {**base, "token": tokens["research"],
                                                          "data": {**ADD, "claim": LONE_SURROGATE}}))
    assert (out["error"], out["rule"]) == ("REFUSED", "schema")
    out = asyncio.run(_through_server("ledger_research", {**base, "token": LONE_SURROGATE, "data": ADD}))
    assert out["error"] == "FORBIDDEN_ACTOR"


def test_read_filters_and_pages(tmp_path: Path) -> None:
    tokens = run(tmp_path)
    for _ in range(5):
        call(T.ledger_research, str(tmp_path), "r1", tokens["research"], "finding.add", ADD)
    page = call(T.ledger_read, str(tmp_path), "r1", tokens["build"], kind="finding", limit=2)
    assert [e["id"] for e in page["entries"]] == ["F1", "F2"]
    nxt = call(T.ledger_read, str(tmp_path), "r1", tokens["build"], kind="finding", limit=2,
               since_seq=page["next_since_seq"])
    assert [e["id"] for e in nxt["entries"]] == ["F3", "F4"]
    last = call(T.ledger_read, str(tmp_path), "r1", tokens["build"], kind="finding", since_seq=5)
    assert ([e["id"] for e in last["entries"]], last["next_since_seq"]) == (["F5"], None)
    assert call(T.ledger_read, str(tmp_path), "r1", tokens["build"], state="corrected")["entries"] == []
    compact = call(T.ledger_read, str(tmp_path), "r1", tokens["build"], kind="finding", compact=True)
    assert all("claim" not in e and e["source"] == {"kind": "file"} for e in compact["entries"])
    assert call(T.ledger_read, str(tmp_path), "r1", tokens["build"], limit=200)["next_since_seq"] is None


def test_max_bytes_counts_utf8_bytes(tmp_path: Path) -> None:
    tokens = run(tmp_path)
    for _ in range(3):
        call(T.ledger_research, str(tmp_path), "r1", tokens["research"], "finding.add",
             {**ADD, "claim": "✓" * 300})
    raw = asyncio.run(T.ledger_read(str(tmp_path), "r1", tokens["build"], kind="finding", max_bytes=2048))
    assert len(raw.encode("utf-8")) <= 2048
    page = json.loads(raw)
    # Two entries would fit in 2048 characters, but not in 2048 UTF-8 bytes.
    assert len(raw) + len(json.dumps(page["entries"][0], ensure_ascii=False)) < 2048
    assert [e["id"] for e in page["entries"]] == ["F1"]
    assert page["next_since_seq"] == 2


@pytest.mark.parametrize(("max_bytes", "count"), [(32768, 10), (262144, 70)])
def test_default_and_largest_page_cuts(tmp_path: Path, max_bytes: int, count: int) -> None:
    tokens = run(tmp_path)
    led = L.Ledger(tmp_path, "r1")
    for _ in range(count):
        led.append("research", "finding.add", {**ADD, "claim": "x" * 4000})
    kwargs: dict[str, Any] = {} if max_bytes == 32768 else {"max_bytes": max_bytes}
    raw = asyncio.run(T.ledger_read(str(tmp_path), "r1", tokens["build"], kind="finding", limit=200, **kwargs))
    page = json.loads(raw)
    assert len(raw.encode("utf-8")) <= max_bytes
    assert page["next_since_seq"] == len(page["entries"]) + 1


def test_compact_keeps_python_fields(tmp_path: Path) -> None:
    tokens = run(tmp_path)
    led = L.Ledger(tmp_path, "r1")
    f1 = led.append("research", "finding.add", ADD).lines[0].id
    d1 = led.append("design", "decision.propose", {"choice": "c", "alternatives": ["z"], "depends_on": [f1],
                                                   "assumptions": ["a"], "reversibility": "easy"}).lines[0].id
    view = call(T.ledger_read, str(tmp_path), "r1", tokens["design"], kind="decision", compact=True)
    entry = view["entries"][0]
    assert (entry["id"], entry["assumptions"], "choice" in entry) == (d1, [{"id": "A1", "state": "unchecked"}], False)


@pytest.mark.parametrize("kwargs", [{"limit": 0}, {"limit": 201}, {"limit": True}, {"max_bytes": 1023},
                                    {"max_bytes": 262145}, {"since_seq": -1}, {"kind": "thing"}])
def test_read_bounds_are_invalid(tmp_path: Path, kwargs: dict[str, Any]) -> None:
    tokens = run(tmp_path)
    assert call(T.ledger_read, str(tmp_path), "r1", tokens["build"], **kwargs)["error"] == "INVALID"


def test_errors_are_codes(tmp_path: Path) -> None:
    tokens = run(tmp_path)
    assert call(T.ledger_research, str(tmp_path), "r2", tokens["research"], "finding.add", ADD)["error"] == "NOT_FOUND"
    assert call(T.ledger_read, str(tmp_path), "r2", tokens["research"])["error"] == "NOT_FOUND"
    assert not (tmp_path / ".weland" / "runs" / "r2").exists()
    assert call(T.ledger_research, str(tmp_path), "../x", tokens["research"], "finding.add", ADD)["error"] == "INVALID"
    path = ledger_path(tmp_path)
    path.write_bytes(path.read_bytes() + b"{}\n")
    assert call(T.ledger_research, str(tmp_path), "r1", tokens["research"], "finding.add", ADD)["error"] == "CORRUPT"
    assert rejections(tmp_path) == []


# --------------------------------------------------------------------------- FR-17


def test_tokens_bind_lane_and_run(tmp_path: Path) -> None:
    tokens = run(tmp_path)
    other = new_run(tmp_path, "r2")[1]
    root = str(tmp_path)
    for bad in (tokens["design"], other["research"], "", "x" * 43):
        out = call(T.ledger_research, root, "r1", bad, "finding.add", ADD)
        assert out["error"] == "FORBIDDEN_ACTOR"
    assert call(T.ledger_read, root, "r1", other["build"])["error"] == "FORBIDDEN_ACTOR"
    assert "error" not in call(T.ledger_read, root, "r1", tokens["design"])
    assert L.Ledger(tmp_path, "r1").read().findings == {}


def test_token_is_checked_before_the_op(tmp_path: Path) -> None:
    run(tmp_path)
    out = call(T.ledger_research, str(tmp_path), "r1", "nope", "stale", {})
    assert out["error"] == "FORBIDDEN_ACTOR"


# --------------------------------------------------------------------------- FR-18


def test_refusals_are_logged_without_tokens_or_data(tmp_path: Path) -> None:
    tokens = run(tmp_path)
    secret = "do-not-log-this-claim"
    call(T.ledger_research, str(tmp_path), "r1", tokens["research"], "finding.add", {"claim": secret})
    call(T.ledger_research, str(tmp_path), "r1", "bad-token", "o" * 100, ADD)
    records = rejections(tmp_path)
    assert [(r["tool"], r["error"], r["rule"]) for r in records] == [
        ("ledger_research", "REFUSED", "schema"), ("ledger_research", "FORBIDDEN_ACTOR", None)]
    assert records[1]["op"] == "o" * 64
    assert set(records[0]) == {"at", "tool", "run_id", "op", "error", "rule"}
    text = ledger_path(tmp_path).with_name("rejections.jsonl").read_text()
    assert secret not in text and tokens["research"] not in text and "bad-token" not in text
    assert L.Ledger(tmp_path, "r1").read().count == 1  # outside the chain


def test_rejections_stop_at_the_cap_and_are_reported(tmp_path: Path) -> None:
    (tmp_path / ".weland").mkdir()
    (tmp_path / ".weland" / "config.toml").write_text("[ledger]\nmax_rejections = 2\n")
    tokens = run(tmp_path)
    for _ in range(4):
        call(T.ledger_build, str(tmp_path), "r1", tokens["build"], "finding.add", {})
    assert len(rejections(tmp_path)) == 2
    assert call(T.ledger_read, str(tmp_path), "r1", tokens["build"])["rejections_capped"] is True
    summary = L.rejection_summary(ledger_path(tmp_path).parent, 2)
    assert summary["counts"] == {"build": {"REFUSED": 2}}


def test_torn_and_malformed_rejection_records_are_skipped(tmp_path: Path) -> None:
    tokens = run(tmp_path)
    call(T.ledger_build, str(tmp_path), "r1", tokens["build"], "finding.add", {})
    path = ledger_path(tmp_path).with_name("rejections.jsonl")
    with path.open("ab") as fh:
        fh.write(b'{"tool": "ledger_build", "err')
    summary = L.rejection_summary(path.parent, 10)
    assert (summary["records"], summary["malformed"]) == (1, 1)


def test_symlinked_rejection_log_is_not_written_through(tmp_path: Path) -> None:
    tokens = run(tmp_path)
    target = tmp_path / "victim"
    target.write_text("keep\n")
    ledger_path(tmp_path).with_name("rejections.jsonl").symlink_to(target)
    out = call(T.ledger_build, str(tmp_path), "r1", tokens["build"], "finding.add", {})
    assert out["error"] == "REFUSED"
    assert target.read_text() == "keep\n"


def test_busy_is_not_logged_and_does_not_block_the_loop(tmp_path: Path) -> None:
    tokens = run(tmp_path)
    fd = os.open(ledger_path(tmp_path).with_name("ledger.lock"), os.O_RDWR)
    fcntl.flock(fd, fcntl.LOCK_EX)
    try:
        async def both() -> tuple[str, int, float]:
            ticks = 0

            async def ticker() -> None:
                nonlocal ticks
                while True:
                    await asyncio.sleep(0.01)
                    ticks += 1

            task = asyncio.create_task(ticker())
            start = time.monotonic()
            out = await T.ledger_research(str(tmp_path), "r1", tokens["research"], "finding.add", ADD)
            task.cancel()
            return out, ticks, time.monotonic() - start

        out, ticks, elapsed = asyncio.run(both())
        assert json.loads(out)["error"] == "BUSY"
        assert 1.5 < elapsed < 5
        assert ticks > 20
    finally:
        os.close(fd)
    assert rejections(tmp_path) == []


def test_a_cancelled_write_still_commits_consistently(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    tokens = run(tmp_path)
    in_worker = threading.Event()
    real = L._fsync

    def slow_fsync(fd: int) -> None:
        in_worker.set()
        time.sleep(0.3)
        real(fd)

    monkeypatch.setattr(L, "_fsync", slow_fsync)

    async def cancel_it() -> None:
        task = asyncio.create_task(
            T.ledger_research(str(tmp_path), "r1", tokens["research"], "finding.add", ADD))
        while not in_worker.is_set():
            await asyncio.sleep(0.01)
        task.cancel()
        await task

    with pytest.raises(asyncio.CancelledError):
        asyncio.run(cancel_it())  # asyncio.run waits for the worker thread before returning
    state = L.Ledger(tmp_path, "r1").read()
    assert sorted(state.findings) == ["F1"]
    page = call(T.ledger_read, str(tmp_path), "r1", tokens["research"], since_seq=1)
    assert [e["id"] for e in page["entries"]] == ["F1"]


def test_eight_concurrent_refusals_are_whole_records(tmp_path: Path) -> None:
    tokens = run(tmp_path)
    barrier = threading.Barrier(8)

    def refuse() -> None:
        barrier.wait()
        asyncio.run(T.ledger_build(str(tmp_path), "r1", tokens["build"], "finding.add", {}))

    threads = [threading.Thread(target=refuse) for _ in range(8)]
    for th in threads:
        th.start()
    for th in threads:
        th.join()
    records = rejections(tmp_path)
    assert len(records) == 8
    assert {(r["tool"], r["error"], r["rule"]) for r in records} == {("ledger_build", "REFUSED", "schema")}


def test_a_read_is_not_held_up_by_a_busy_write(tmp_path: Path) -> None:
    """Through the server: with LOCK_SH held, the read returns while the write waits to BUSY."""
    from lib import server

    tokens = run(tmp_path)
    fd = os.open(ledger_path(tmp_path).with_name("ledger.lock"), os.O_RDWR)
    fcntl.flock(fd, fcntl.LOCK_SH)
    order: list[str] = []

    async def named(name: str, args: dict[str, Any]) -> str:
        result = await server.mcp.call_tool(name, args)
        order.append(name)
        blocks: Any = result[0] if isinstance(result, tuple) else result
        return str(blocks[0].text)

    async def both() -> list[str]:
        return list(await asyncio.gather(
            named("ledger_build", {"project_root": str(tmp_path), "run_id": "r1", "token": tokens["build"],
                                   "op": "finding.add", "data": ADD}),
            named("ledger_read", {"project_root": str(tmp_path), "run_id": "r1", "token": tokens["build"]})))

    try:
        build, read = asyncio.run(both())
    finally:
        os.close(fd)
    assert order == ["ledger_read", "ledger_build"]
    assert json.loads(build)["error"] == "BUSY"
    assert json.loads(read)["head"]["seq"] == 0


def test_a_held_rejection_log_never_blocks_past_the_deadline(tmp_path: Path) -> None:
    tokens = run(tmp_path)
    log = ledger_path(tmp_path).with_name("rejections.jsonl")
    log.write_text("")
    fd = os.open(log, os.O_RDWR)
    fcntl.flock(fd, fcntl.LOCK_EX)
    try:
        start = time.monotonic()
        assert call(T.ledger_read, str(tmp_path), "r1", tokens["build"])["error"] == "BUSY"
        out = call(T.ledger_build, str(tmp_path), "r1", tokens["build"], "finding.add", {})
        assert out["error"] == "REFUSED"  # the refusal stands; only its record is dropped
        assert time.monotonic() - start < 5
    finally:
        os.close(fd)
    assert log.read_text() == ""


def test_file_errors_are_codes_without_paths(tmp_path: Path) -> None:
    tokens = run(tmp_path)
    ledger_path(tmp_path).with_name("rejections.jsonl").mkdir()  # reading it fails with EISDIR
    out = call(T.ledger_read, str(tmp_path), "r1", tokens["build"])
    assert out == {"error": "INVALID", "detail": "ledger I/O error (EISDIR)"}
