"""The ledger's file format, genesis and verification (ticket 0100, FR-1–FR-3, FR-15). Weland-owned."""

from __future__ import annotations

import hashlib
import json
import os
import re
import threading
from pathlib import Path

import pytest
from ledger_support import (
    CHECKS,
    decision,
    finding,
    ledger_path,
    new_run,
    settled,
    slice_of,
)

from lib import ledger as L
from lib import weland_paths as wp

# --------------------------------------------------------------------------- FR-1


def test_paths() -> None:
    assert (wp.RUNS_DIR, wp.LEDGER_FILE, wp.LEDGER_LOCK, wp.REJECTIONS_FILE) == (
        ".weland/runs", "ledger.jsonl", "ledger.lock", "rejections.jsonl")


@pytest.mark.parametrize("run_id", ["", "-a", "A", "a_b", "a/b", "..", "a" * 64, "a\n"])
def test_bad_run_ids_are_invalid(tmp_path: Path, run_id: str) -> None:
    with pytest.raises(L.LedgerError) as err:
        L.Ledger(tmp_path, run_id).init(list(CHECKS))
    assert err.value.code == "INVALID"
    assert not (tmp_path / ".weland").exists()


def test_longest_run_id_is_valid(tmp_path: Path) -> None:
    new_run(tmp_path, "a" * 63)
    assert ledger_path(tmp_path, "a" * 63).is_file()


def test_init_creates_only_under_weland(tmp_path: Path) -> None:
    project = tmp_path / "p"
    with pytest.raises(L.LedgerError) as err:
        L.Ledger(project, "r1").init(list(CHECKS))
    assert err.value.code == "INVALID"
    assert not project.exists()
    project.mkdir()
    new_run(project)
    assert sorted(p.name for p in (project / ".weland" / "runs" / "r1").iterdir()) == ["ledger.jsonl", "ledger.lock"]


def test_symlinked_runs_dir_escaping_the_project_is_invalid(tmp_path: Path) -> None:
    project, outside = tmp_path / "p", tmp_path / "outside"
    (project / ".weland").mkdir(parents=True)
    outside.mkdir()
    (project / ".weland" / "runs").symlink_to(outside)
    with pytest.raises(L.LedgerError) as err:
        L.Ledger(project, "r1").init(list(CHECKS))
    assert err.value.code == "INVALID"
    assert list(outside.iterdir()) == []


@pytest.mark.parametrize("link", [".weland", ".weland/runs/r1"])
def test_symlinked_weland_or_run_dir_is_invalid_and_creates_nothing(tmp_path: Path, link: str) -> None:
    project, outside = tmp_path / "p", tmp_path / "outside"
    (project / link).parent.mkdir(parents=True)
    outside.mkdir()
    (project / link).symlink_to(outside)
    for call in (lambda: L.Ledger(project, "r1").init(list(CHECKS)), lambda: L.Ledger(project, "r1").read()):
        with pytest.raises(L.LedgerError) as err:
            call()
        assert err.value.code == "INVALID"
    assert list(outside.iterdir()) == []


def test_weland_that_is_a_file_is_invalid(tmp_path: Path) -> None:
    (tmp_path / ".weland").write_text("")
    with pytest.raises(L.LedgerError) as err:
        L.Ledger(tmp_path, "r1").init(list(CHECKS))
    assert err.value.code == "INVALID"


def test_concurrent_inits_one_wins(tmp_path: Path) -> None:
    barrier = threading.Barrier(2)
    results: list[object] = []

    def init() -> None:
        led = L.Ledger(tmp_path, "r1", lock_timeout=10)
        barrier.wait()
        try:
            results.append(led.init(list(CHECKS))[1])
        except L.LedgerError as exc:
            results.append(exc.code)

    threads = [threading.Thread(target=init) for _ in range(2)]
    for th in threads:
        th.start()
    for th in threads:
        th.join()
    assert sorted(map(str, (r if isinstance(r, str) else "tokens" for r in results))) == ["REFUSED", "tokens"]
    assert L.Ledger(tmp_path, "r1").read().count == 1


def test_copied_ledger_is_corrupt_in_another_run(tmp_path: Path) -> None:
    new_run(tmp_path, "a")
    (tmp_path / ".weland" / "runs" / "b").mkdir()
    ledger_path(tmp_path, "b").write_bytes(ledger_path(tmp_path, "a").read_bytes())
    with pytest.raises(L.LedgerError) as err:
        L.Ledger(tmp_path, "b").read()
    assert err.value.code == "CORRUPT"
    assert err.value.detail.startswith("ledger line 0: genesis names run 'a'")


def test_failed_genesis_write_leaves_no_ledger(tmp_path: Path) -> None:
    def torn(fd: int, payload: bytes) -> None:
        os.write(fd, payload[:10])
        raise OSError(28, "No space left on device")

    led = L.Ledger(tmp_path, "r1", _write=torn)
    with pytest.raises(L.LedgerError) as err:
        led.init(list(CHECKS))
    assert (err.value.code, err.value.detail) == ("INVALID", "ledger I/O error (ENOSPC)")
    assert not ledger_path(tmp_path).exists()
    new_run(tmp_path)


def test_symlinked_ledger_file_is_invalid(tmp_path: Path) -> None:
    run = tmp_path / ".weland" / "runs" / "r1"
    run.mkdir(parents=True)
    (tmp_path / "elsewhere").write_text("")
    (run / "ledger.jsonl").symlink_to(tmp_path / "elsewhere")
    with pytest.raises(L.LedgerError) as err:
        L.Ledger(tmp_path, "r1").read()
    assert err.value.code == "INVALID"


def test_init_twice_is_refused(tmp_path: Path) -> None:
    led, _ = new_run(tmp_path)
    before = ledger_path(tmp_path).read_bytes()
    with pytest.raises(L.LedgerError) as err:
        led.init(list(CHECKS))
    assert err.value.code == "REFUSED"
    assert ledger_path(tmp_path).read_bytes() == before


def test_missing_ledger_is_not_found_and_creates_nothing(tmp_path: Path) -> None:
    with pytest.raises(L.LedgerError) as err:
        L.Ledger(tmp_path, "r1").read()
    assert err.value.code == "NOT_FOUND"
    (tmp_path / ".weland" / "runs" / "r1").mkdir(parents=True)
    with pytest.raises(L.LedgerError) as err:
        L.Ledger(tmp_path, "r1").append("research", "finding.add", {})
    assert err.value.code == "NOT_FOUND"
    assert list((tmp_path / ".weland" / "runs" / "r1").iterdir()) == []


def test_genesis_pins_defaults_checks_and_token_hashes(tmp_path: Path) -> None:
    led, tokens = new_run(tmp_path)
    state = led.read()
    assert (state.max_flips, state.max_entries, state.lane_reserve, state.max_corrections,
            state.max_rejections) == (2, 5000, 200, 3, 1000)
    assert list(state.checks) == ["C1"]
    assert state.checks["C1"].state == "failing"
    assert state.checks["C1"].command == ("python3", "-m", "pytest", "-q")
    assert set(tokens) == {"research", "design", "build"}
    assert len(set(tokens.values())) == 3
    genesis = json.loads(ledger_path(tmp_path).read_text().splitlines()[0])
    assert genesis["data"]["token_hashes"] == {
        lane: hashlib.sha256(t.encode()).hexdigest() for lane, t in tokens.items()}
    assert all(t not in ledger_path(tmp_path).read_text() for t in tokens.values())


def test_budgets_come_from_config(tmp_path: Path) -> None:
    (tmp_path / ".weland").mkdir()
    (tmp_path / ".weland" / "config.toml").write_text(
        "[ledger]\nmax_flips = 0\nmax_entries = 50\nlane_reserve = 10\nmax_corrections = 1\nmax_rejections = 4\n")
    led, _ = new_run(tmp_path)
    state = led.read()
    assert (state.max_flips, state.max_entries, state.lane_reserve, state.max_corrections,
            state.max_rejections) == (0, 50, 10, 1, 4)


@pytest.mark.parametrize("body", [
    *(f"{key} = {bad}" for key in L.BUDGET_DEFAULTS for bad in ("true", "-1", "1.5", '"1"')),
    "max_entries = 10\nlane_reserve = 10", "max_flip = 0",
])
def test_bad_budgets_are_invalid(tmp_path: Path, body: str) -> None:
    (tmp_path / ".weland").mkdir()
    (tmp_path / ".weland" / "config.toml").write_text(f"[ledger]\n{body}\n")
    with pytest.raises(L.LedgerError) as err:
        new_run(tmp_path)
    assert err.value.code == "INVALID"
    assert not (tmp_path / ".weland" / "runs").exists()


@pytest.mark.parametrize("checks", [
    [{"covers": "x", "command": []}],
    [{"covers": "x", "command": "pytest"}],
    [{"covers": "", "command": ["pytest"]}],
    [{"covers": "x", "command": ["pytest"], "shell": True}],
    "pytest",
])
def test_bad_checks_are_refused(tmp_path: Path, checks: object) -> None:
    with pytest.raises(L.LedgerError) as err:
        L.Ledger(tmp_path, "r1").init(checks)
    assert err.value.code == "REFUSED"


# --------------------------------------------------------------------------- FR-2


def test_lines_are_canonical_and_chained(tmp_path: Path) -> None:
    led, _ = new_run(tmp_path)
    fid = finding(led, claim="naïve ✓")
    raw = ledger_path(tmp_path).read_bytes()
    assert raw.endswith(b"\n")
    lines = raw.decode().splitlines()
    prev = ""
    for seq, text in enumerate(lines):
        obj = json.loads(text)
        assert set(obj) == {"seq", "prev", "hash", "at", "actor", "op", "id", "data", "result", "cause"}
        assert text == json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)
        body = {k: v for k, v in obj.items() if k != "hash"}
        digest = hashlib.sha256(json.dumps(body, sort_keys=True, separators=(",", ":"),
                                           ensure_ascii=False).encode()).hexdigest()
        assert (obj["seq"], obj["prev"], obj["hash"]) == (seq, prev, digest)
        prev = obj["hash"]
    assert "naïve ✓" in raw.decode()
    assert json.loads(lines[1])["id"] == fid == "F1"
    assert json.loads(lines[1])["at"] == "2026-12-20T00:00:01+00:00"


def test_python_assigns_ids_and_records_derivations_in_result(tmp_path: Path) -> None:
    led, _ = new_run(tmp_path)
    f1 = finding(led)
    proposed = decision(led, [f1], assumptions=["a", "b"])
    assert proposed.lines[0].id == "D1"
    assert L.thaw(proposed.lines[0].result) == {"assumptions": ["A1", "A2"]}
    approve = led.append("lead", "decision.approve", {"id": "D1", "assumptions_accepted": ["A2", "A1"]})
    assert approve.lines[0].id == "E1"
    assert L.thaw(approve.lines[0].result) == {"accepted": ["A1", "A2"]}
    assert led.append("lead", "finding.correct", {"id": f1, "claim": "x is z"}).lines[0].id == f1


def test_ids_from_callers_are_refused(tmp_path: Path) -> None:
    led, _ = new_run(tmp_path)
    with pytest.raises(L.LedgerError) as err:
        led.append("research", "finding.add", {"id": "F9", "claim": "c", "confidence": "low",
                                               "source": {"kind": "doc", "ref": "r"}})
    assert err.value.code == "REFUSED"


# --------------------------------------------------------------------------- FR-3


def _rewrite(path: Path, seq: int, change: dict[str, object], *, rechain: bool) -> None:
    lines = [json.loads(t) for t in path.read_text().splitlines()]
    lines[seq].update(change)
    if rechain:
        prev = lines[seq - 1]["hash"] if seq else ""
        for obj in lines[seq:]:
            obj["prev"] = prev
            obj["hash"] = L.line_hash(obj)
            prev = obj["hash"]
    path.write_bytes(b"".join(L.canonical(obj) + b"\n" for obj in lines))


def _corrupt_seq(tmp_path: Path) -> int:
    """The first bad seq that both a read and a write name."""
    with pytest.raises(L.LedgerError) as err:
        L.Ledger(tmp_path, "r1").read()
    with pytest.raises(L.LedgerError) as err2:
        L.Ledger(tmp_path, "r1").append("research", "finding.add", {})
    seqs = []
    for e in (err.value, err2.value):
        assert e.code == "CORRUPT"
        match = re.match(r"ledger line (\d+): ", e.detail)
        assert match, e.detail
        seqs.append(int(match.group(1)))
    assert seqs[0] == seqs[1]
    return seqs[0]


def _cascade_run(tmp_path: Path) -> L.Ledger:
    led, _ = new_run(tmp_path)
    f1 = finding(led)
    d1 = settled(led, [f1])
    slice_of(led, [d1])
    led.append("research", "finding.correct", {"id": f1, "claim": "x is z"})
    return led


def test_unchained_edit_is_corrupt(tmp_path: Path) -> None:
    _cascade_run(tmp_path)
    _rewrite(ledger_path(tmp_path), 1, {"data": {"claim": "forged", "confidence": "high",
                                                 "source": {"kind": "file", "ref": "a.py:1"}}}, rechain=False)
    assert _corrupt_seq(tmp_path) == 1


def test_dropped_cascade_line_is_corrupt_even_rechained(tmp_path: Path) -> None:
    _cascade_run(tmp_path)
    path = ledger_path(tmp_path)
    lines = [json.loads(t) for t in path.read_text().splitlines()]
    assert [o["op"] for o in lines[-3:]] == ["finding.correct", "stale", "stale"]
    kept = lines[:-1]
    prev = ""
    for obj in kept:
        obj["prev"], obj["hash"] = prev, L.line_hash({**obj, "prev": prev})
        prev = obj["hash"]
    path.write_bytes(b"".join(L.canonical(o) + b"\n" for o in kept))
    assert _corrupt_seq(tmp_path) == 7


def _rechain_all(path: Path, lines: list[dict[str, object]]) -> None:
    prev = ""
    for obj in lines:
        obj["prev"] = prev
        obj["hash"] = L.line_hash(obj)
        prev = str(obj["hash"])
    path.write_bytes(b"".join(L.canonical(o) + b"\n" for o in lines))


def _lines(path: Path) -> list[dict[str, object]]:
    return [json.loads(t) for t in path.read_text().splitlines()]


def test_extra_cascade_line_is_corrupt_even_rechained(tmp_path: Path) -> None:
    _cascade_run(tmp_path)
    path = ledger_path(tmp_path)
    lines = _lines(path)
    extra = {**lines[-1], "id": "D1", "seq": 8}
    _rechain_all(path, [*lines, extra])
    assert _corrupt_seq(tmp_path) == 8


@pytest.mark.parametrize(("seq", "change"), [
    (7, {"id": "S9"}),        # re-pointed cascade line
    (6, {"cause": 4}),        # cause names the wrong seq
    (1, {"id": "F7"}),        # edited assigned id
    (1, {"seq": True}),       # bool seq: True == 1, so only the type check refuses it
])
def test_edited_lines_are_corrupt_even_rechained(tmp_path: Path, seq: int, change: dict[str, object]) -> None:
    _cascade_run(tmp_path)
    path = ledger_path(tmp_path)
    lines = _lines(path)
    lines[seq].update(change)
    _rechain_all(path, lines)
    assert _corrupt_seq(tmp_path) == seq


def test_broken_prev_alone_is_corrupt(tmp_path: Path) -> None:
    _cascade_run(tmp_path)
    path = ledger_path(tmp_path)
    lines = _lines(path)
    lines[3]["prev"] = "0" * 64
    lines[3]["hash"] = L.line_hash(lines[3])  # its own hash is right; only the link is broken
    path.write_bytes(b"".join(L.canonical(o) + b"\n" for o in lines))
    assert _corrupt_seq(tmp_path) == 3


def test_seq_gap_is_corrupt(tmp_path: Path) -> None:
    _cascade_run(tmp_path)
    path = ledger_path(tmp_path)
    lines = _lines(path)
    del lines[2]  # the rest keep their numbers: 0, 1, 3, 4, ...
    _rechain_all(path, lines)
    assert _corrupt_seq(tmp_path) == 2


def test_replay_accepts_refused_gate_lines(tmp_path: Path) -> None:
    led, _ = new_run(tmp_path)
    f1 = finding(led)
    s1 = slice_of(led, [settled(led, [f1])])
    led.append("research", "finding.correct", {"id": f1, "claim": "z"})
    L.record_slice_gate(tmp_path, "r1", s1, True, "ok")
    state = L.Ledger(tmp_path, "r1").read()
    assert state.slices[s1].state == "stale"
    assert L.thaw(state.slices[s1].gate) == {"passed": True, "summary": "ok"}
    last = json.loads(ledger_path(tmp_path).read_text().splitlines()[-1])
    assert (last["op"], last["result"]) == ("slice.gate", {"transition": "refused", "rule": "rule-2",
                                                           "blocked_by": ["D1"]})


def test_derived_line_outside_a_cascade_is_corrupt(tmp_path: Path) -> None:
    led, _ = new_run(tmp_path)
    f1 = finding(led)
    d1 = settled(led, [f1])
    path = ledger_path(tmp_path)
    head = json.loads(path.read_text().splitlines()[-1])
    forged = {"seq": head["seq"] + 1, "prev": head["hash"], "at": head["at"], "actor": "python",
              "op": "stale", "id": d1, "data": {}, "result": None, "cause": None}
    forged["hash"] = L.line_hash(forged)
    with path.open("ab") as fh:
        fh.write(L.canonical(forged) + b"\n")
    assert _corrupt_seq(tmp_path) == forged['seq']


def test_wrong_result_is_corrupt_even_rechained(tmp_path: Path) -> None:
    led, _ = new_run(tmp_path)
    decision(led, [finding(led)], assumptions=["a"])
    _rewrite(ledger_path(tmp_path), 2, {"result": {"assumptions": ["A7"]}}, rechain=True)
    assert _corrupt_seq(tmp_path) == 2


def test_illegal_op_rechained_is_corrupt(tmp_path: Path) -> None:
    led, _ = new_run(tmp_path)
    finding(led)
    _rewrite(ledger_path(tmp_path), 1, {"actor": "design"}, rechain=True)
    assert _corrupt_seq(tmp_path) == 1


def test_true_is_not_one(tmp_path: Path) -> None:
    led, _ = new_run(tmp_path)
    L.record_check_result(tmp_path, "r1", "C1", True)
    _rewrite(ledger_path(tmp_path), 1, {"data": {"id": "C1", "passed": 1}}, rechain=True)
    assert _corrupt_seq(tmp_path) == 1


def test_legal_rechained_forgery_is_accepted(tmp_path: Path) -> None:
    """The known limit (FR-3): the chain is tamper-evidence, not authentication."""
    led, _ = new_run(tmp_path)
    finding(led)
    _rewrite(ledger_path(tmp_path), 1, {"data": {"claim": "forged", "confidence": "low",
                                                 "source": {"kind": "doc", "ref": "r"}}}, rechain=True)
    assert L.Ledger(tmp_path, "r1").read().findings["F1"].claim == "forged"


def _last(raw: bytes, new: bytes) -> bytes:
    """``raw`` with its last line replaced by ``new``."""
    return raw[: raw.rstrip(b"\n").rfind(b"\n") + 1] + new + b"\n"


@pytest.mark.parametrize(("mutate", "seq"), [
    (lambda raw: raw[:-1], 1),                                           # torn tail
    (lambda raw: raw.replace(b'"seq":1', b'"seq":1.0', 1), 1),           # float seq
    (lambda raw: raw.replace(b'{"actor"', b'{"actor":"x","actor"', 1), 0),  # duplicate key
    (lambda raw: raw.replace(b'"cause":null', b'"cause":NaN', 1), 0),    # constant
    (lambda raw: raw.replace(b'","', b'", "', 1), 0),                    # not canonical
    (lambda raw: b"", 0),                                                # empty
    (lambda raw: b"\xff\n", 0),                                          # bad UTF-8
    (lambda raw: b"[" * 100000 + b"\n", 0),                              # deep nesting
    (lambda raw: raw.replace(b'"claim":"x is y"', b'"claim":"\\ud800"', 1), 1),  # lone surrogate
    (lambda raw: _last(raw, b'{"seq":' + b"1" * 5000 + b"}"), 1),       # 5000-digit int
])
def test_unparseable_ledgers_are_corrupt(tmp_path: Path, mutate, seq: int) -> None:  # type: ignore[no-untyped-def]  # parametrized lambda
    led, _ = new_run(tmp_path)
    finding(led)
    path = ledger_path(tmp_path)
    path.write_bytes(mutate(path.read_bytes()))
    assert _corrupt_seq(tmp_path) == seq


def test_genesis_must_be_line_zero(tmp_path: Path) -> None:
    led, _ = new_run(tmp_path)
    finding(led)
    _rewrite(ledger_path(tmp_path), 0, {"data": {"run_id": "r1"}}, rechain=True)
    assert _corrupt_seq(tmp_path) == 0


def test_a_non_genesis_line_at_seq_zero_is_corrupt(tmp_path: Path) -> None:
    led, _ = new_run(tmp_path)
    finding(led)
    path = ledger_path(tmp_path)
    lines = _lines(path)[1:]
    lines[0]["seq"] = 0
    _rechain_all(path, lines)
    assert _corrupt_seq(tmp_path) == 0


# --------------------------------------------------------------------------- FR-15


@pytest.mark.parametrize("data", [
    {"claim": "", "confidence": "low", "source": {"kind": "doc", "ref": "r"}},
    {"claim": "x" * 4001, "confidence": "low", "source": {"kind": "doc", "ref": "r"}},
    {"claim": chr(0xD800), "confidence": "low", "source": {"kind": "doc", "ref": "r"}},
    {"claim": 7, "confidence": "low", "source": {"kind": "doc", "ref": "r"}},
    {"claim": "c", "confidence": "certain", "source": {"kind": "doc", "ref": "r"}},
    {"claim": "c", "confidence": "low", "source": {"kind": "web", "ref": "r"}},
    {"claim": "c", "confidence": "low", "source": {"kind": "doc", "ref": "r", "x": 1}},
    {"claim": "c", "confidence": "low"},
    {"claim": "c", "confidence": "low", "source": {"kind": "doc", "ref": "r"}, "extra": 1},
])
def test_finding_schema_limits(tmp_path: Path, data: dict[str, object]) -> None:
    led, _ = new_run(tmp_path)
    before = ledger_path(tmp_path).read_bytes()
    with pytest.raises(L.LedgerError) as err:
        led.append("research", "finding.add", data)
    assert (err.value.code, err.value.rule) == ("REFUSED", "schema")
    assert ledger_path(tmp_path).read_bytes() == before


def test_limits_at_the_boundary_pass(tmp_path: Path) -> None:
    led, _ = new_run(tmp_path)
    f1 = finding(led, claim="x" * 4000)
    data = {"choice": "c", "alternatives": ["a"] * 100, "depends_on": [f1], "assumptions": [],
            "reversibility": "easy"}
    assert led.append("design", "decision.propose", data).lines[0].id == "D1"
    data["alternatives"] = ["a"] * 101
    before = ledger_path(tmp_path).read_bytes()
    with pytest.raises(L.LedgerError) as err:
        led.append("design", "decision.propose", data)
    assert (err.value.code, err.value.rule) == ("REFUSED", "schema")
    assert ledger_path(tmp_path).read_bytes() == before


@pytest.mark.parametrize("value", [1, 0, "true", None])
def test_bool_fields_are_bools(tmp_path: Path, value: object) -> None:
    led, _ = new_run(tmp_path)
    with pytest.raises(L.LedgerError) as err:
        led.append("python", "check.result", {"id": "C1", "passed": value})
    assert err.value.rule == "schema"


@pytest.mark.parametrize(("actor", "op", "rule"), [("research", "bogus", "op"), ("design", "finding.add", "actor")])
def test_deep_data_still_gets_the_earlier_refusal(tmp_path: Path, actor: str, op: str, rule: str) -> None:
    led, _ = new_run(tmp_path)
    deep: object = "x"
    for _ in range(10000):
        deep = [deep]
    with pytest.raises(L.LedgerError) as err:
        led.append(actor, op, {"claim": deep})
    flat = pytest.raises(L.LedgerError)
    with flat as flat_err:
        led.append(actor, op, {"claim": "x"})
    assert (err.value.rule, err.value.detail) == (rule, flat_err.value.detail)


def test_long_run_ids_are_cut_in_errors(tmp_path: Path) -> None:
    with pytest.raises(L.LedgerError) as err:
        L.Ledger(tmp_path, "x" * 100000).read()
    assert err.value.code == "INVALID"
    assert err.value.detail == f"invalid run id {'x' * 60!r}..."
    with pytest.raises(L.LedgerError) as err:
        L.Ledger(tmp_path, 10**5000).read()  # type: ignore[arg-type]  # a non-str id from a Python caller
    assert (err.value.code, err.value.detail) == ("INVALID", "invalid run id: got int, not a string")


def test_deep_data_is_refused_not_crashing(tmp_path: Path) -> None:
    led, _ = new_run(tmp_path)
    deep: object = "x"
    for _ in range(10000):
        deep = [deep]
    with pytest.raises(L.LedgerError) as err:
        led.append("research", "finding.add", {"claim": deep})
    assert err.value.rule == "schema"


def test_state_entries_keep_every_seq(tmp_path: Path) -> None:
    led, _ = new_run(tmp_path)
    f1 = finding(led)
    led.append("research", "finding.correct", {"id": f1, "confidence": "low"})
    assert led.read().findings[f1].history == (1, 2)


def test_lock_file_is_not_followed(tmp_path: Path) -> None:
    led, _ = new_run(tmp_path)
    lock = ledger_path(tmp_path).with_name("ledger.lock")
    lock.unlink()
    os.symlink(tmp_path / "target", lock)
    with pytest.raises(L.LedgerError) as err:
        led.read()
    assert err.value.code == "INVALID"
