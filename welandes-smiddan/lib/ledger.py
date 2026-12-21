"""A run's ledger: findings, decisions, slices and checks, and #22's rules (ticket 0100).

Weland-owned. The ledger is an append-only JSONL file at
``.weland/runs/<run-id>/ledger.jsonl``. Every line is the canonical JSON of one
event; the state of every entry is the replay of the file. Python is the only
writer and the only judge: :func:`apply` validates one op against the current
state and returns the op's own line plus every line it derives (the *cascade*:
``stale`` lines and ``escalation`` events), and :func:`replay` re-runs every
op line through the same code and requires the stored lines to be exactly what
it derives. So a hand edit that does not re-chain the hashes, or one that drops,
adds or re-points a derived line, makes every read and write fail with
``CORRUPT``. A legal line forged and re-chained by someone with write access is
*not* detected: the chain is tamper-evidence, not authentication.

Three channels write it:

- lanes (``research``, ``design``, ``build``), through the MCP tools in
  ``lib/ledger_tools.py``, each with its actor fixed by the tool and a token;
- the lead, through this module's CLI (``init``, ``show`` and the lead ops);
- Python, through :func:`record_check_result` and :func:`record_slice_gate`,
  which take a verdict the caller computed and are reachable from neither MCP
  nor the CLI.

Stdlib only.
"""

from __future__ import annotations

import argparse
import contextlib
import dataclasses
import errno
import fcntl
import hashlib
import hmac
import json
import logging
import math
import os
import secrets
import sys
import time
from collections.abc import Callable, Iterator, Mapping, Sequence, Set
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from types import MappingProxyType
from typing import Any

if __name__ == "__main__":  # run as a script: make `lib` importable
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from lib import settings, weland_paths

logger = logging.getLogger(__name__)

# --------------------------------------------------------------------------- vocabulary

LANES = ("research", "design", "build")
ACTORS = (*LANES, "lead", "python")

#: Error codes, and the CLI exit status each maps to (FR-14).
EXIT_CODES = {
    "REFUSED": 1, "ESCALATED": 1, "FORBIDDEN_ACTOR": 1,
    "INVALID": 2, "CORRUPT": 3, "NOT_FOUND": 4, "BUSY": 5,
}

#: Genesis budgets: ``[ledger]`` key in ``.weland/config.toml`` → default.
BUDGET_DEFAULTS = {
    "max_flips": 2, "max_entries": 5000, "lane_reserve": 200,
    "max_corrections": 3, "max_rejections": 1000,
}

#: Seconds the CLI (and an in-process caller, by default) waits for a lock.
CLI_LOCK_TIMEOUT = 10.0

MAX_TEXT = 4000
MAX_ITEMS = 100

FINDING_STATES = ("live", "corrected", "retracted")
DECISION_STATES = ("proposed", "settled", "approved", "stale", "overturned")
SLICE_STATES = ("building", "green", "stale", "reverted")
SOURCE_KINDS = ("file", "doc", "build")
CONFIDENCES = ("low", "medium", "high")
REVERSIBILITY = ("easy", "hard")

#: Ops only Python derives; valid only inside the cascade of an op line.
DERIVED_OPS = ("stale", "escalation")

LINE_KEYS = frozenset({"seq", "prev", "hash", "at", "actor", "op", "id", "data", "result", "cause"})


class LedgerError(Exception):
    """A refusal or failure with one of the :data:`EXIT_CODES` codes."""

    def __init__(self, code: str, detail: str, rule: str | None = None) -> None:
        super().__init__(f"{code}: {detail}")
        self.code = code
        self.detail = detail
        self.rule = rule

    def to_json(self) -> dict[str, Any]:
        payload: dict[str, Any] = {"error": self.code, "detail": self.detail}
        if self.rule is not None:
            payload["rule"] = self.rule
        return payload


def _refuse(detail: str, rule: str) -> LedgerError:
    return LedgerError("REFUSED", detail, rule)


#: Longest caller value an error detail echoes.
ECHO_CHARS = 64


def _short(value: Any) -> str:
    """``repr(value)`` cut to :data:`ECHO_CHARS`, for echoing caller input in a detail."""
    text = repr(value)
    return text if len(text) <= ECHO_CHARS else text[:ECHO_CHARS] + "..."


# --------------------------------------------------------------------------- canonical form


def freeze(value: Any) -> Any:
    """A deep, immutable copy of JSON-shaped ``value``: dicts → mappings, lists → tuples."""
    if isinstance(value, Mapping):
        return MappingProxyType({key: freeze(item) for key, item in value.items()})
    if isinstance(value, (list, tuple)):
        return tuple(freeze(item) for item in value)
    return value


def thaw(value: Any) -> Any:
    """The plain-JSON form of a frozen value."""
    if isinstance(value, Mapping):
        return {key: thaw(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [thaw(item) for item in value]
    return value


def canonical(obj: Any) -> bytes:
    """The one serialization Weland stores and hashes (FR-2)."""
    text = json.dumps(thaw(obj), sort_keys=True, separators=(",", ":"),
                      ensure_ascii=False, allow_nan=False)
    return text.encode("utf-8")


def line_hash(fields: Mapping[str, Any]) -> str:
    """sha256 of a line's canonical form with ``hash`` removed."""
    return hashlib.sha256(canonical({k: v for k, v in fields.items() if k != "hash"})).hexdigest()


@dataclass(frozen=True)
class Line:
    seq: int
    prev: str
    hash: str
    at: str
    actor: str
    op: str
    id: str
    data: Mapping[str, Any]
    result: Mapping[str, Any] | None
    cause: int | None

    def to_plain(self) -> dict[str, Any]:
        return {f.name: thaw(getattr(self, f.name)) for f in dataclasses.fields(self)}

    def encode(self) -> bytes:
        return canonical(self.to_plain())


# --------------------------------------------------------------------------- entries


@dataclass(frozen=True)
class Check:
    id: str
    covers: str
    command: tuple[str, ...]
    state: str = "failing"
    history: tuple[int, ...] = ()


@dataclass(frozen=True)
class Finding:
    id: str
    claim: str
    source: Mapping[str, str]
    confidence: str
    state: str
    last_actor: str
    corrections: int = 0
    escalation: str | None = None
    history: tuple[int, ...] = ()


@dataclass(frozen=True)
class Assumption:
    id: str
    text: str
    state: str = "unchecked"


@dataclass(frozen=True)
class Decision:
    id: str
    choice: str
    alternatives: tuple[str, ...]
    depends_on: tuple[str, ...]
    assumptions: tuple[Assumption, ...]
    reversibility: str
    state: str
    #: Overturns and vetoes over the decision's life (FR-4, FR-6).
    flips: int = 0
    #: Overturns and vetoes since its last resolution, which rule 5 counts (FR-11).
    flips_since: int = 0
    needs_approval: bool = False
    accepted: tuple[str, ...] = ()
    escalation: str | None = None
    history: tuple[int, ...] = ()

    def unchecked(self) -> tuple[str, ...]:
        return tuple(a.id for a in self.assumptions if a.state == "unchecked")


@dataclass(frozen=True)
class Slice:
    id: str
    implements: tuple[str, ...]
    files: tuple[str, ...]
    state: str = "building"
    gate: Mapping[str, Any] | None = None
    history: tuple[int, ...] = ()


@dataclass(frozen=True)
class Event:
    id: str
    kind: str  # approval | veto | escalation | resolution
    target: str
    state: str = ""  # escalations: open | resolved
    reason: str = ""
    accepted: tuple[str, ...] = ()
    history: tuple[int, ...] = ()


Entry = Check | Finding | Decision | Slice | Event

KINDS: dict[str, str] = {"C": "check", "F": "finding", "D": "decision", "S": "slice", "E": "event"}


@dataclass(frozen=True)
class State:
    """The replayed ledger. Maps are read-only views; entries are frozen."""

    run_id: str
    max_flips: int
    max_entries: int
    lane_reserve: int
    max_corrections: int
    max_rejections: int
    token_hashes: Mapping[str, str]
    checks: Mapping[str, Check]
    findings: Mapping[str, Finding]
    decisions: Mapping[str, Decision]
    slices: Mapping[str, Slice]
    events: Mapping[str, Event]
    counters: Mapping[str, int]
    count: int
    head_seq: int
    head_hash: str

    def entries(self) -> Iterator[Entry]:
        yield from self.checks.values()
        yield from self.findings.values()
        yield from self.decisions.values()
        yield from self.slices.values()
        yield from self.events.values()

    def open_escalations(self) -> list[str]:
        return [e.id for e in self.events.values() if e.kind == "escalation" and e.state == "open"]

    def to_plain(self) -> dict[str, Any]:
        """A plain-data snapshot (dicts and lists), safe to compare and serialize."""
        out: dict[str, Any] = {}
        for f in dataclasses.fields(self):
            value = getattr(self, f.name)
            if isinstance(value, Mapping):
                value = {k: entry_to_plain(v) if dataclasses.is_dataclass(v) else v
                         for k, v in value.items()}
            out[f.name] = value
        return out


def entry_to_plain(entry: Any) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for f in dataclasses.fields(entry):
        value = getattr(entry, f.name)
        if isinstance(value, tuple) and value and dataclasses.is_dataclass(value[0]):
            value = [entry_to_plain(v) for v in value]
        out[f.name] = thaw(value)
    return out


# --------------------------------------------------------------------------- the builder


class _Builder:
    """The mutable fold :func:`replay` and :func:`apply` work on; frozen by :meth:`freeze`."""

    def __init__(self) -> None:
        self.run_id = ""
        self.params: dict[str, int] = {}
        self.token_hashes: dict[str, str] = {}
        self.checks: dict[str, Check] = {}
        self.findings: dict[str, Finding] = {}
        self.decisions: dict[str, Decision] = {}
        self.slices: dict[str, Slice] = {}
        self.events: dict[str, Event] = {}
        self.counters: dict[str, int] = dict.fromkeys(("F", "D", "A", "S", "C", "E"), 0)
        self.count = 0
        self.head_seq = -1
        self.head_hash = ""
        self.out: list[Line] = []

    @classmethod
    def from_state(cls, state: State) -> _Builder:
        b = cls()
        b.run_id = state.run_id
        b.params = {k: getattr(state, k) for k in BUDGET_DEFAULTS}
        b.token_hashes = dict(state.token_hashes)
        b.checks, b.findings = dict(state.checks), dict(state.findings)
        b.decisions, b.slices, b.events = dict(state.decisions), dict(state.slices), dict(state.events)
        b.counters = dict(state.counters)
        b.count, b.head_seq, b.head_hash = state.count, state.head_seq, state.head_hash
        return b

    def freeze(self) -> State:
        return State(
            run_id=self.run_id, token_hashes=MappingProxyType(dict(self.token_hashes)),
            checks=MappingProxyType(dict(self.checks)), findings=MappingProxyType(dict(self.findings)),
            decisions=MappingProxyType(dict(self.decisions)), slices=MappingProxyType(dict(self.slices)),
            events=MappingProxyType(dict(self.events)), counters=MappingProxyType(dict(self.counters)),
            count=self.count, head_seq=self.head_seq, head_hash=self.head_hash, **self.params,
        )

    def next_id(self, prefix: str) -> str:
        self.counters[prefix] += 1
        return f"{prefix}{self.counters[prefix]}"

    def emit(self, *, at: str, actor: str, op: str, id: str, data: Mapping[str, Any],
             result: Mapping[str, Any] | None = None, cause: int | None = None) -> Line:
        fields: dict[str, Any] = {
            "seq": self.head_seq + 1, "prev": self.head_hash, "at": at, "actor": actor,
            "op": op, "id": id, "data": freeze(data),
            "result": None if result is None else freeze(result), "cause": cause,
        }
        line = Line(hash=line_hash(fields), **fields)
        self.head_seq, self.head_hash = line.seq, line.hash
        self.count += 1
        self.out.append(line)
        return line

    def touch(self, store: dict[str, Any], key: str, seq: int, **changes: Any) -> None:
        entry = store[key]
        store[key] = dataclasses.replace(entry, history=(*entry.history, seq), **changes)


# --------------------------------------------------------------------------- data validation


def _text(data: Mapping[str, Any], key: str) -> str:
    value = data.get(key)
    if type(value) is not str or not value or len(value) > MAX_TEXT:
        raise _refuse(f"{key!r} must be a non-empty string of at most {MAX_TEXT} characters", "schema")
    try:
        value.encode("utf-8")
    except UnicodeEncodeError:
        raise _refuse(f"{key!r} is not valid UTF-8", "schema") from None
    return value


def _texts(data: Mapping[str, Any], key: str, *, allow_empty: bool = True) -> tuple[str, ...]:
    value = data.get(key)
    if type(value) is not list or len(value) > MAX_ITEMS or (not allow_empty and not value):
        raise _refuse(f"{key!r} must be a list of at most {MAX_ITEMS} items", "schema")
    return tuple(_text({key: item}, key) for item in value)


def _choice(data: Mapping[str, Any], key: str, allowed: Sequence[str]) -> str:
    value = data.get(key)
    if type(value) is not str or value not in allowed:
        raise _refuse(f"{key!r} must be one of {', '.join(allowed)}", "schema")
    return value


def _flag(data: Mapping[str, Any], key: str) -> bool:
    value = data.get(key)
    if type(value) is not bool:
        raise _refuse(f"{key!r} must be true or false", "schema")
    return value


def _keys(data: Mapping[str, Any], required: Set[str], optional: Set[str] = frozenset()) -> None:
    if not isinstance(data, Mapping):
        raise _refuse("data must be an object", "schema")
    keys = set(data)
    if not required <= keys:
        raise _refuse(f"missing keys: {', '.join(sorted(required - keys))}", "schema")
    if keys - required - optional:
        raise _refuse(f"unexpected keys: {', '.join(sorted(keys - required - optional))}", "schema")


def _ref(value: Any, store: Mapping[str, Any], prefix: str) -> str:
    if type(value) is not str or not value.startswith(prefix) or value not in store:
        raise LedgerError("NOT_FOUND", f"no {KINDS.get(prefix, prefix)} {_short(value)}")
    return value


def _refs(data: Mapping[str, Any], key: str, store: Mapping[str, Any], prefix: str,
          *, allow_empty: bool = True) -> tuple[str, ...]:
    value = data.get(key)
    if type(value) is not list or len(value) > MAX_ITEMS or (not allow_empty and not value):
        raise _refuse(f"{key!r} must be a list of at most {MAX_ITEMS} ids", "schema")
    return tuple(dict.fromkeys(_ref(item, store, prefix) for item in value))


# --------------------------------------------------------------------------- op handlers

Handler = Callable[[_Builder, str, Mapping[str, Any], str], None]


def _escalated(detail: str) -> LedgerError:
    return LedgerError("ESCALATED", f"{detail} is escalated; the lead must resolve it", "rule-5")


def _budget(b: _Builder, actor: str, extra: int) -> None:
    """Refuse when ``extra`` more lines would pass the run's budget (FR-12)."""
    limit = b.params["max_entries"]
    if actor in LANES:
        lane_limit = limit - b.params["lane_reserve"]
        if b.count + extra > lane_limit:
            raise _refuse(f"lane budget of {lane_limit} lines reached", "lane_reserve")
    if b.count + extra > limit:
        raise _refuse(f"ledger budget of {limit} lines reached", "max_entries")


def _stale_slices(b: _Builder, decision_ids: Sequence[str], at: str, cause: int) -> None:
    targets = set(decision_ids)
    for sid, slc in b.slices.items():
        if slc.state in ("building", "green") and targets & set(slc.implements):
            line = b.emit(at=at, actor="python", op="stale", id=sid, data={}, cause=cause)
            b.touch(b.slices, sid, line.seq, state="stale")


def _stale_decisions(b: _Builder, decision_ids: Sequence[str], at: str, cause: int) -> list[str]:
    staled = []
    for did in decision_ids:
        if b.decisions[did].state in ("proposed", "settled", "approved"):
            line = b.emit(at=at, actor="python", op="stale", id=did, data={}, cause=cause)
            b.touch(b.decisions, did, line.seq, state="stale")
            staled.append(did)
    return staled


def _escalate(b: _Builder, store: dict[str, Any], target: str, reason: str, at: str, cause: int) -> None:
    if store[target].escalation is not None:
        return  # one open escalation per entry; the lead resolves it once
    eid = b.next_id("E")
    line = b.emit(at=at, actor="python", op="escalation", id=eid,
                  data={"target": target, "reason": reason}, cause=cause)
    b.events[eid] = Event(id=eid, kind="escalation", target=target, state="open", reason=reason,
                          history=(line.seq,))
    b.touch(store, target, line.seq, escalation=eid)


def _decision_order(ids: Sequence[str]) -> list[str]:
    return sorted(ids, key=lambda i: int(i[1:]))


def _finding_change(b: _Builder, actor: str, data: Mapping[str, Any], at: str, *, retract: bool) -> None:
    fid = _ref(data.get("id"), b.findings, "F")
    finding = b.findings[fid]
    if actor in LANES:
        if finding.escalation:
            raise _escalated(f"finding {fid}")
        if finding.last_actor == "lead":
            raise _refuse(f"finding {fid} was last changed by the lead", "lead-finding")
    _budget(b, actor, 1)
    if finding.state == "retracted":
        raise _refuse(f"finding {fid} is retracted", "transition")
    changes: dict[str, Any] = {"last_actor": actor}
    if retract:
        changes["state"] = "retracted"
    else:
        changes["state"] = "corrected"
        if "claim" in data:
            changes["claim"] = data["claim"]
        if "source" in data:
            changes["source"] = freeze(data["source"])
        if "confidence" in data:
            changes["confidence"] = data["confidence"]
    if actor in LANES:
        changes["corrections"] = finding.corrections + 1
    line = b.emit(at=at, actor=actor, op="finding.retract" if retract else "finding.correct", id=fid, data=data)
    b.touch(b.findings, fid, line.seq, **changes)
    citing = _decision_order([d for d, dec in b.decisions.items() if fid in dec.depends_on])
    _stale_slices(b, _stale_decisions(b, citing, at, line.seq), at, line.seq)
    if actor in LANES and changes["corrections"] > b.params["max_corrections"]:
        _escalate(b, b.findings, fid, "max_corrections", at, line.seq)


def _source(data: Mapping[str, Any]) -> Mapping[str, str]:
    src = data.get("source")
    if not isinstance(src, Mapping):
        raise _refuse("'source' must be an object", "schema")
    _keys(src, {"kind", "ref"})
    # ``ref`` is model text (a path, for kind ``file``), never opened here.
    return {"kind": _choice(src, "kind", SOURCE_KINDS), "ref": _text(src, "ref")}


def op_finding_add(b: _Builder, actor: str, data: Mapping[str, Any], at: str) -> None:
    _keys(data, {"claim", "source", "confidence"})
    claim, source = _text(data, "claim"), _source(data)
    confidence = _choice(data, "confidence", CONFIDENCES)
    _budget(b, actor, 1)
    fid = b.next_id("F")
    line = b.emit(at=at, actor=actor, op="finding.add", id=fid, data=data)
    b.findings[fid] = Finding(id=fid, claim=claim, source=freeze(source), confidence=confidence,
                              state="live", last_actor=actor, history=(line.seq,))


def op_finding_correct(b: _Builder, actor: str, data: Mapping[str, Any], at: str) -> None:
    _keys(data, {"id"}, {"claim", "source", "confidence"})
    if len(data) == 1:
        raise _refuse("a correction must change claim, source or confidence", "schema")
    if "claim" in data:
        _text(data, "claim")
    if "source" in data:
        _source(data)
    if "confidence" in data:
        _choice(data, "confidence", CONFIDENCES)
    _finding_change(b, actor, data, at, retract=False)


def op_finding_retract(b: _Builder, actor: str, data: Mapping[str, Any], at: str) -> None:
    _keys(data, {"id", "reason"})
    _text(data, "reason")
    _finding_change(b, actor, data, at, retract=True)


def _decision(b: _Builder, data: Mapping[str, Any]) -> Decision:
    return b.decisions[_ref(data.get("id"), b.decisions, "D")]


def _decision_escalation(b: _Builder, decision: Decision, actor: str) -> None:
    """ESCALATED for a lane op on an escalated decision or one citing an escalated finding."""
    if actor not in LANES:
        return
    if decision.escalation:
        raise _escalated(f"decision {decision.id}")
    for fid in decision.depends_on:
        if b.findings[fid].escalation:
            raise _escalated(f"finding {fid}")


def op_decision_propose(b: _Builder, actor: str, data: Mapping[str, Any], at: str) -> None:
    _keys(data, {"choice", "alternatives", "depends_on", "assumptions", "reversibility"}, {"id"})
    choice, alternatives = _text(data, "choice"), _texts(data, "alternatives")
    texts = _texts(data, "assumptions")
    reversibility = _choice(data, "reversibility", REVERSIBILITY)
    depends_on = _refs(data, "depends_on", b.findings, "F")
    old = _decision(b, data) if "id" in data else None
    if old is not None:
        _decision_escalation(b, old, actor)
    for fid in depends_on:
        if b.findings[fid].escalation:
            raise _escalated(f"finding {fid}")
    _budget(b, actor, 1)
    for fid in depends_on:
        if b.findings[fid].state == "retracted":
            raise _refuse(f"finding {fid} is retracted", "rule-1")
    if old is not None and old.state not in ("proposed", "stale", "overturned"):
        raise _refuse(f"decision {old.id} is {old.state}; only proposed, stale or overturned "
                      "decisions can be revised", "transition")
    did = old.id if old is not None else b.next_id("D")
    assumptions = tuple(Assumption(id=b.next_id("A"), text=t) for t in texts)
    line = b.emit(at=at, actor=actor, op="decision.propose", id=did, data=data,
                  result={"assumptions": [a.id for a in assumptions]})
    needs = reversibility == "hard" or (old is not None and old.needs_approval)
    fields: dict[str, Any] = dict(choice=choice, alternatives=alternatives, depends_on=depends_on,
                  assumptions=assumptions, reversibility=reversibility, state="proposed",
                  needs_approval=needs, accepted=())
    if old is None:
        b.decisions[did] = Decision(id=did, history=(line.seq,), **fields)
    else:
        b.touch(b.decisions, did, line.seq, **fields)


def op_decision_settle(b: _Builder, actor: str, data: Mapping[str, Any], at: str) -> None:
    _keys(data, {"id"})
    decision = _decision(b, data)
    _decision_escalation(b, decision, actor)
    _budget(b, actor, 1)
    if decision.state != "proposed":
        raise _refuse(f"decision {decision.id} is {decision.state}, not proposed", "transition")
    if decision.unchecked():
        raise _refuse(f"decision {decision.id} rests on unchecked assumptions "
                      f"{', '.join(decision.unchecked())}", "rule-3")
    for fid in decision.depends_on:
        if b.findings[fid].state == "retracted":
            raise _refuse(f"decision {decision.id} cites retracted finding {fid}", "rule-3")
    line = b.emit(at=at, actor=actor, op="decision.settle", id=decision.id, data=data)
    b.touch(b.decisions, decision.id, line.seq, state="settled")


def _overturn(b: _Builder, actor: str, data: Mapping[str, Any], at: str, *, veto: bool) -> None:
    _keys(data, {"id", "reason"})
    _text(data, "reason")
    decision = _decision(b, data)
    _decision_escalation(b, decision, actor)
    _budget(b, actor, 1)
    if decision.state not in ("proposed", "settled", "approved", "stale"):
        raise _refuse(f"decision {decision.id} is {decision.state}", "transition")
    changes: dict[str, Any] = {"state": "overturned", "flips": decision.flips + 1,
                               "flips_since": decision.flips_since + 1}
    if veto:
        eid = b.next_id("E")
        line = b.emit(at=at, actor=actor, op="decision.veto", id=eid, data=data)
        b.events[eid] = Event(id=eid, kind="veto", target=decision.id, reason=data["reason"],
                              history=(line.seq,))
        changes["needs_approval"] = True
    else:
        line = b.emit(at=at, actor=actor, op="decision.overturn", id=decision.id, data=data)
    b.touch(b.decisions, decision.id, line.seq, **changes)
    _stale_slices(b, [decision.id], at, line.seq)
    if changes["flips_since"] > b.params["max_flips"]:
        _escalate(b, b.decisions, decision.id, "max_flips", at, line.seq)


def op_decision_overturn(b: _Builder, actor: str, data: Mapping[str, Any], at: str) -> None:
    _overturn(b, actor, data, at, veto=False)


def op_decision_veto(b: _Builder, actor: str, data: Mapping[str, Any], at: str) -> None:
    _overturn(b, actor, data, at, veto=True)


def op_assumption_check(b: _Builder, actor: str, data: Mapping[str, Any], at: str) -> None:
    _keys(data, {"id", "assumption", "holds"}, {"finding"})
    holds = _flag(data, "holds")
    if holds and "finding" not in data:
        raise _refuse("an assumption that holds must cite a finding", "schema")
    decision = _decision(b, data)
    aid = data.get("assumption")
    match = [a for a in decision.assumptions if a.id == aid]
    if not match:
        raise LedgerError("NOT_FOUND", f"decision {decision.id} has no assumption {_short(aid)}")
    fid = _ref(data["finding"], b.findings, "F") if "finding" in data else None
    _decision_escalation(b, decision, actor)
    if fid is not None and b.findings[fid].escalation:
        raise _escalated(f"finding {fid}")
    _budget(b, actor, 1)
    if decision.state not in ("proposed", "settled", "approved"):
        raise _refuse(f"decision {decision.id} is {decision.state}", "transition")
    if match[0].state != "unchecked":
        raise _refuse(f"assumption {aid} is already {match[0].state}", "transition")
    if fid is not None and b.findings[fid].state == "retracted":
        raise _refuse(f"finding {fid} is retracted", "rule-3")
    assumptions = tuple(dataclasses.replace(a, state="holds" if holds else "false") if a.id == aid else a
                        for a in decision.assumptions)
    depends_on = decision.depends_on
    if holds and fid is not None and fid not in depends_on:
        depends_on = (*depends_on, fid)
    line = b.emit(at=at, actor=actor, op="assumption.check", id=decision.id, data=data)
    b.touch(b.decisions, decision.id, line.seq, assumptions=assumptions, depends_on=depends_on)
    if not holds:
        _stale_slices(b, _stale_decisions(b, [decision.id], at, line.seq), at, line.seq)


def _ready(decision: Decision) -> bool:
    if decision.needs_approval:
        return decision.state == "approved"
    return decision.state in ("settled", "approved")


def op_slice_add(b: _Builder, actor: str, data: Mapping[str, Any], at: str) -> None:
    _keys(data, {"implements", "files"})
    implements = _refs(data, "implements", b.decisions, "D", allow_empty=False)
    # Model-written paths, checked only as text: any later consumer (gate
    # scoping, hooks) must contain them against the project root itself.
    files = _texts(data, "files")
    for did in implements:
        _decision_escalation(b, b.decisions[did], actor)
    _budget(b, actor, 1)
    for did in implements:
        dec = b.decisions[did]
        if not _ready(dec):
            need = "approved" if dec.needs_approval else "settled or approved"
            raise _refuse(f"decision {did} is {dec.state}; a slice needs it {need}", "rule-4")
    sid = b.next_id("S")
    line = b.emit(at=at, actor=actor, op="slice.add", id=sid, data=data)
    b.slices[sid] = Slice(id=sid, implements=implements, files=files, history=(line.seq,))


def _slice(b: _Builder, data: Mapping[str, Any], actor: str) -> Slice:
    slc = b.slices[_ref(data.get("id"), b.slices, "S")]
    for did in slc.implements:
        _decision_escalation(b, b.decisions[did], actor)
    return slc


def op_slice_revert(b: _Builder, actor: str, data: Mapping[str, Any], at: str) -> None:
    _keys(data, {"id", "reason"})
    _text(data, "reason")
    slc = _slice(b, data, actor)
    _budget(b, actor, 1)
    if slc.state == "reverted":
        raise _refuse(f"slice {slc.id} is already reverted", "transition")
    line = b.emit(at=at, actor=actor, op="slice.revert", id=slc.id, data=data)
    b.touch(b.slices, slc.id, line.seq, state="reverted")


def op_decision_approve(b: _Builder, actor: str, data: Mapping[str, Any], at: str) -> None:
    _keys(data, {"id"}, {"assumptions_accepted"})
    accepted = data.get("assumptions_accepted", [])
    if type(accepted) is not list or len(accepted) > MAX_ITEMS or any(type(a) is not str for a in accepted):
        raise _refuse("'assumptions_accepted' must be a list of assumption ids", "schema")
    decision = _decision(b, data)
    _budget(b, actor, 1)
    if decision.state not in ("proposed", "settled"):
        raise _refuse(f"decision {decision.id} is {decision.state}", "transition")
    if sorted(set(accepted)) != sorted(decision.unchecked()) or len(set(accepted)) != len(accepted):
        raise _refuse(f"approval must accept exactly the unchecked assumptions "
                      f"[{', '.join(decision.unchecked())}]", "rule-3")
    for fid in decision.depends_on:
        if b.findings[fid].state == "retracted":
            raise _refuse(f"decision {decision.id} cites retracted finding {fid}", "rule-3")
    eid = b.next_id("E")
    ordered = [a for a in decision.unchecked() if a in accepted]
    line = b.emit(at=at, actor=actor, op="decision.approve", id=eid, data=data, result={"accepted": ordered})
    b.events[eid] = Event(id=eid, kind="approval", target=decision.id, accepted=tuple(ordered),
                          history=(line.seq,))
    b.touch(b.decisions, decision.id, line.seq, state="approved", needs_approval=True,
            accepted=tuple(ordered))


def op_escalation_resolve(b: _Builder, actor: str, data: Mapping[str, Any], at: str) -> None:
    _keys(data, {"id"})
    escalation = b.events[_ref(data.get("id"), b.events, "E")]
    if escalation.kind != "escalation":
        raise LedgerError("NOT_FOUND", f"{escalation.id} is not an escalation")
    _budget(b, actor, 1)
    if escalation.state != "open":
        raise _refuse(f"escalation {escalation.id} is already resolved", "transition")
    eid = b.next_id("E")
    line = b.emit(at=at, actor=actor, op="escalation.resolve", id=eid, data=data)
    b.events[eid] = Event(id=eid, kind="resolution", target=escalation.id, history=(line.seq,))
    b.touch(b.events, escalation.id, line.seq, state="resolved")
    target = escalation.target
    if target.startswith("D"):
        b.touch(b.decisions, target, line.seq, escalation=None, flips_since=0)
    else:
        b.touch(b.findings, target, line.seq, escalation=None, corrections=0)


def op_check_result(b: _Builder, actor: str, data: Mapping[str, Any], at: str) -> None:
    _keys(data, {"id", "passed"})
    passed = _flag(data, "passed")
    cid = _ref(data.get("id"), b.checks, "C")
    _budget(b, actor, 1)
    line = b.emit(at=at, actor=actor, op="check.result", id=cid, data=data)
    b.touch(b.checks, cid, line.seq, state="passing" if passed else "failing")


def op_slice_gate(b: _Builder, actor: str, data: Mapping[str, Any], at: str) -> None:
    _keys(data, {"id", "passed", "summary"})
    passed, summary = _flag(data, "passed"), _text(data, "summary")
    slc = _slice(b, data, actor)
    _budget(b, actor, 1)
    state, result = slc.state, None
    if not passed and slc.state == "green":
        state = "building"
    elif passed and slc.state in ("building", "stale"):
        blocked = [d for d in slc.implements if not _ready(b.decisions[d])]
        if blocked:
            result = {"transition": "refused", "rule": "rule-2", "blocked_by": blocked}
        else:
            state = "green"
    line = b.emit(at=at, actor=actor, op="slice.gate", id=slc.id, data=data, result=result)
    b.touch(b.slices, slc.id, line.seq, state=state, gate=freeze({"passed": passed, "summary": summary}))


_FINDING_ACTORS = ("research", "build", "lead")

OPS: dict[str, tuple[tuple[str, ...], Handler]] = {
    "finding.add": (_FINDING_ACTORS, op_finding_add),
    "finding.correct": (_FINDING_ACTORS, op_finding_correct),
    "finding.retract": (_FINDING_ACTORS, op_finding_retract),
    "decision.propose": (("design",), op_decision_propose),
    "decision.settle": (("design",), op_decision_settle),
    "decision.overturn": (("design",), op_decision_overturn),
    "assumption.check": (("design",), op_assumption_check),
    "slice.add": (("build",), op_slice_add),
    "slice.revert": (("build",), op_slice_revert),
    "decision.approve": (("lead",), op_decision_approve),
    "decision.veto": (("lead",), op_decision_veto),
    "escalation.resolve": (("lead",), op_escalation_resolve),
    "check.result": (("python",), op_check_result),
    "slice.gate": (("python",), op_slice_gate),
}

LEAD_OPS = ("finding.add", "finding.correct", "finding.retract",
            "decision.approve", "decision.veto", "escalation.resolve")
PYTHON_OPS = ("check.result", "slice.gate")


MAX_DEPTH = 8


def _shallow(value: Any) -> bool:
    """Whether JSON-shaped ``value`` nests at most :data:`MAX_DEPTH` levels (checked iteratively)."""
    stack = [(value, 0)]
    while stack:
        item, depth = stack.pop()
        if isinstance(item, (Mapping, list, tuple)):
            if depth >= MAX_DEPTH:
                return False
            children = item.values() if isinstance(item, Mapping) else item
            stack.extend((child, depth + 1) for child in children)
    return True


def _check_actor(actor: str, op: str) -> Handler:
    """FR-5's first checks, op then actor; the op's handler when both pass."""
    if op not in OPS:
        raise _refuse(f"unknown op {_short(op)}", "op")
    actors, handler = OPS[op]
    if actor not in actors:
        raise _refuse(f"{_short(actor)} may not run {op}", "actor")
    return handler


def _run_op(b: _Builder, actor: str, op: str, data: Any, at: str) -> list[Line]:
    handler = _check_actor(actor, op)
    if not isinstance(data, Mapping):
        raise _refuse("data must be an object", "schema")
    if not _shallow(data):
        raise _refuse(f"data nests deeper than {MAX_DEPTH} levels", "schema")
    start = len(b.out)
    handler(b, actor, data, at)
    lines = b.out[start:]
    _budget(b, actor, 0)
    return lines


@dataclass(frozen=True)
class Applied:
    lines: tuple[Line, ...]
    state: State


def apply(state: State, actor: str, op: str, data: Mapping[str, Any], *, at: str) -> Applied:
    """Validate one op against ``state``; return its lines and the new state.

    Pure: ``state`` is never changed, and a refusal raises :class:`LedgerError`.
    """
    if not _shallow(data):  # before thaw, which recurses; FR-5's earlier checks come first
        _check_actor(actor, op)
        raise _refuse(f"data nests deeper than {MAX_DEPTH} levels", "schema")
    b = _Builder.from_state(state)
    lines = _run_op(b, actor, op, thaw(data), at)
    return Applied(tuple(lines), b.freeze())


# --------------------------------------------------------------------------- genesis


def _budgets(project_root: Path) -> dict[str, int]:
    try:
        table = settings.read_table(project_root / settings.SETTINGS_FILE, "ledger")
    except settings.SettingsError as exc:
        raise LedgerError("INVALID", str(exc)) from exc
    unknown = sorted(set(table) - set(BUDGET_DEFAULTS))
    if unknown:
        raise LedgerError("INVALID", f"[ledger] has unknown keys: {', '.join(unknown)}")
    values = {}
    for key, default in BUDGET_DEFAULTS.items():
        value = table.get(key, default)
        if type(value) is not int or value < 0:
            raise LedgerError("INVALID", f"[ledger] {key} must be a non-negative integer")
        values[key] = value
    if values["lane_reserve"] >= values["max_entries"]:
        raise LedgerError("INVALID", "[ledger] lane_reserve must be below max_entries")
    return values


def _checks(data: Mapping[str, Any]) -> list[dict[str, Any]]:
    _keys(data, {"checks"})
    raw = data["checks"]
    if type(raw) is not list or len(raw) > MAX_ITEMS:
        raise _refuse(f"'checks' must be a list of at most {MAX_ITEMS} checks", "schema")
    checks = []
    for item in raw:
        if not isinstance(item, Mapping):
            raise _refuse("each check must be an object", "schema")
        _keys(item, {"covers", "command"})
        checks.append({"covers": _text(item, "covers"),
                       "command": list(_texts(item, "command", allow_empty=False))})
    return checks


def _genesis(b: _Builder, line: Line) -> None:
    """Fold line 0 into ``b``, validating it as strictly as a new genesis."""
    data = thaw(line.data)
    if (line.seq, line.prev, line.op, line.actor, line.result, line.cause) != (0, "", "init", "lead", None, None):
        raise ValueError("line 0 is not a genesis line")
    expected = {"run_id", "checks", "token_hashes", *BUDGET_DEFAULTS}
    if not isinstance(data, dict) or set(data) != expected or line.id != data["run_id"]:
        raise ValueError("genesis fields")
    if type(data["run_id"]) is not str or weland_paths.RUN_ID_PATTERN.fullmatch(data["run_id"]) is None:
        raise ValueError("genesis run id")
    for key in BUDGET_DEFAULTS:
        if type(data[key]) is not int or data[key] < 0:
            raise ValueError(f"genesis {key}")
    if data["lane_reserve"] >= data["max_entries"]:
        raise ValueError("genesis lane_reserve")
    hashes = data["token_hashes"]
    if not isinstance(hashes, dict) or set(hashes) != set(LANES) or not all(
            type(h) is str and len(h) == 64 and all(c in "0123456789abcdef" for c in h) for h in hashes.values()):
        raise ValueError("genesis token hashes")
    b.run_id = data["run_id"]
    b.params = {key: data[key] for key in BUDGET_DEFAULTS}
    b.token_hashes = dict(hashes)
    for item in _checks({"checks": data["checks"]}):
        cid = b.next_id("C")
        b.checks[cid] = Check(id=cid, covers=item["covers"], command=tuple(item["command"]), history=(0,))
    b.count, b.head_seq, b.head_hash = 1, 0, line.hash


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


# --------------------------------------------------------------------------- parse and replay


class _DuplicateKey(ValueError):
    pass


def _no_duplicates(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, value in pairs:
        if key in out:
            raise _DuplicateKey(f"duplicate key {key!r}")
        out[key] = value
    return out


def _no_constants(name: str) -> Any:
    raise ValueError(f"non-finite number {name}")


def _corrupt(seq: int, why: str) -> LedgerError:
    return LedgerError("CORRUPT", f"ledger line {seq}: {why}")


def parse(raw: bytes) -> list[Line]:
    """Every line of ``raw``, each checked for canonical form, chain and hash (FR-3)."""
    if not raw:
        raise _corrupt(0, "the ledger is empty")
    chunks = raw.split(b"\n")
    if chunks[-1] != b"":
        raise _corrupt(len(chunks) - 1, "torn last line (no newline)")
    lines: list[Line] = []
    prev = ""
    for seq, chunk in enumerate(chunks[:-1]):
        try:
            obj = json.loads(chunk.decode("utf-8"), object_pairs_hook=_no_duplicates,
                             parse_constant=_no_constants)
            if not isinstance(obj, dict) or set(obj) != LINE_KEYS:
                raise ValueError("wrong fields")
            if type(obj["seq"]) is not int or obj["seq"] != seq:
                raise ValueError("sequence")
            if not all(type(obj[k]) is str for k in ("prev", "hash", "at", "actor", "op", "id")):
                raise ValueError("field types")
            if not isinstance(obj["data"], dict) or not (obj["result"] is None or isinstance(obj["result"], dict)):
                raise ValueError("data or result")
            if not (obj["cause"] is None or type(obj["cause"]) is int):
                raise ValueError("cause")
            if canonical(obj) != chunk:
                raise ValueError("not in canonical form")
        except (ValueError, UnicodeError, RecursionError) as exc:
            raise _corrupt(seq, str(exc) or type(exc).__name__) from None
        if obj["prev"] != prev:
            raise _corrupt(seq, "broken chain")
        if line_hash(obj) != obj["hash"]:
            raise _corrupt(seq, "hash mismatch")
        prev = obj["hash"]
        lines.append(Line(**{**obj, "data": freeze(obj["data"]),
                             "result": None if obj["result"] is None else freeze(obj["result"])}))
    return lines


def replay(lines: Sequence[Line]) -> State:
    """Fold ``lines`` into a :class:`State`, re-deriving every derived line (FR-3)."""
    b = _Builder()
    if not lines:
        raise _corrupt(0, "no genesis line")
    try:
        _genesis(b, lines[0])
    except (ValueError, LedgerError) as exc:
        raise _corrupt(0, f"bad genesis: {exc}") from None
    i = 1
    while i < len(lines):
        line = lines[i]
        if line.op in DERIVED_OPS or line.cause is not None or line.actor not in ACTORS:
            raise _corrupt(line.seq, f"{line.op} outside the cascade of an op line")
        b.out = []
        try:
            expected = _run_op(b, line.actor, line.op, thaw(line.data), line.at)
        except LedgerError as exc:
            raise _corrupt(line.seq, f"illegal op ({exc.detail})") from None
        for k, want in enumerate(expected):
            if i + k >= len(lines) or lines[i + k].encode() != want.encode():
                raise _corrupt(line.seq + k, "line differs from what the rules derive")
        i += len(expected)
    return b.freeze()


def load(raw: bytes) -> State:
    return replay(parse(raw))


# --------------------------------------------------------------------------- file layer


def now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


_O_FLAGS = os.O_NOFOLLOW | os.O_CLOEXEC


def _open(path: Path, flags: int, mode: int = 0o644) -> int:
    try:
        return os.open(path, flags | _O_FLAGS, mode)
    except OSError as exc:
        if exc.errno == errno.ELOOP or os.path.islink(path):  # a symlinked run file
            raise LedgerError("INVALID", f"{path.name} is a symlink") from None
        raise


def _flock(fd: int, *, exclusive: bool, deadline: float) -> None:
    """``flock`` ``fd`` without blocking past ``deadline``; BUSY when it passes."""
    mode = (fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH) | fcntl.LOCK_NB
    while True:
        try:
            fcntl.flock(fd, mode)
            return
        except BlockingIOError:
            if time.monotonic() >= deadline:
                raise LedgerError("BUSY", "the ledger is locked by another caller; retry") from None
            time.sleep(0.01)


@contextlib.contextmanager
def _locked(lock_path: Path, *, exclusive: bool, deadline: float) -> Iterator[None]:
    """Hold ``flock`` on a descriptor of our own until the block exits, or fail BUSY at ``deadline``."""
    fd = _open(lock_path, os.O_RDWR | os.O_CREAT)
    try:
        _flock(fd, exclusive=exclusive, deadline=deadline)
        yield
    finally:
        os.close(fd)


def io_error(exc: OSError, run_id: str) -> LedgerError:
    """A path-free LedgerError for a file-system failure; the full error goes to the log."""
    logger.warning("ledger I/O error in run %s", run_id, exc_info=exc)
    name = errno.errorcode.get(exc.errno or 0, type(exc).__name__)
    return LedgerError("INVALID", f"ledger I/O error ({name})")


@contextlib.contextmanager
def _mapped_io(run_id: str) -> Iterator[None]:
    """Turn ``OSError`` into :func:`io_error`; LedgerError and cancellation pass through."""
    try:
        yield
    except OSError as exc:
        raise io_error(exc, run_id) from None


def _fsync_dir(path: Path) -> None:
    """Best-effort fsync of a directory, so a new entry in it survives a crash."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_CLOEXEC)
    except OSError as exc:
        logger.warning("could not open %s to sync it: %s", path, exc)
        return
    try:
        os.fsync(fd)
    except OSError as exc:
        logger.warning("could not sync %s: %s", path, exc)
    finally:
        os.close(fd)


def _fsync(fd: int) -> None:
    full = getattr(fcntl, "F_FULLFSYNC", None)
    if full is not None:
        try:
            fcntl.fcntl(fd, full)
            return
        except OSError:
            pass  # not every filesystem supports it; fall back to fsync
    os.fsync(fd)


def _write_all(fd: int, payload: bytes) -> None:
    view = memoryview(payload)
    while view:
        written = os.write(fd, view)
        view = view[written:]


def _read_all(fd: int) -> bytes:
    """Every byte from ``fd``'s current offset to its end."""
    chunks = []
    while chunk := os.read(fd, 1 << 20):
        chunks.append(chunk)
    return b"".join(chunks)


@dataclass
class Ledger:
    """One run's ledger file. Every method takes the lock it needs (FR-12)."""

    project_root: str | Path
    run_id: str
    clock: Callable[[], str] = now
    lock_timeout: float = CLI_LOCK_TIMEOUT
    #: Test seam: called between writing and fsync.
    _write: Callable[[int, bytes], None] = field(default=_write_all, repr=False)

    def _dir(self, *, create: bool = False) -> Path:
        try:
            return weland_paths.run_dir(self.project_root, self.run_id, create=create)
        except weland_paths.RunPathError as exc:
            raise LedgerError("INVALID", str(exc)) from None
        except FileNotFoundError:
            raise LedgerError("NOT_FOUND", f"no run {_short(self.run_id)}") from None
        except OSError as exc:
            raise io_error(exc, self.run_id) from None

    def _load(self, run: Path) -> State:
        state = load(self._raw(run))
        if state.run_id != self.run_id:
            raise LedgerError("CORRUPT", f"ledger line 0: genesis names run {state.run_id!r}, "
                                         f"not {self.run_id!r}")
        return state

    def _existing(self) -> Path:
        """The run directory of a ledger that exists; NOT_FOUND creates nothing."""
        run = self._dir()
        if not os.path.lexists(run / weland_paths.LEDGER_FILE):
            raise LedgerError("NOT_FOUND", f"run {_short(self.run_id)} has no ledger")
        return run

    def _deadline(self, deadline: float | None) -> float:
        return deadline if deadline is not None else time.monotonic() + self.lock_timeout

    def _raw(self, run: Path) -> bytes:
        try:
            fd = _open(run / weland_paths.LEDGER_FILE, os.O_RDONLY)
        except FileNotFoundError:
            raise LedgerError("NOT_FOUND", f"run {self.run_id!r} has no ledger") from None
        try:
            return _read_all(fd)
        finally:
            os.close(fd)

    def init(self, checks: Any, *, token_factory: Callable[[], str] = lambda: secrets.token_urlsafe(32),
             deadline: float | None = None) -> tuple[State, dict[str, str]]:
        """Create the run's ledger; return its state and the lane tokens (shown once)."""
        with _mapped_io(self.run_id):
            return self._init(checks, token_factory, deadline)

    def _init(self, checks: Any, token_factory: Callable[[], str],
              deadline: float | None) -> tuple[State, dict[str, str]]:
        if not isinstance(checks, list):
            raise _refuse("'checks' must be a list", "schema")
        items = _checks({"checks": checks})
        budgets = _budgets(Path(self.project_root))
        run = self._dir(create=True)
        tokens = {lane: token_factory() for lane in LANES}
        data = {"run_id": self.run_id, "checks": items, **budgets,
                "token_hashes": {lane: token_hash(t) for lane, t in tokens.items()}}
        fields: dict[str, Any] = {"seq": 0, "prev": "", "at": self.clock(), "actor": "lead", "op": "init",
                                  "id": self.run_id, "data": data, "result": None, "cause": None}
        line = Line(hash=line_hash(fields), **{**fields, "data": freeze(data)})
        with _locked(run / weland_paths.LEDGER_LOCK, exclusive=True, deadline=self._deadline(deadline)):
            try:
                fd = _open(run / weland_paths.LEDGER_FILE, os.O_WRONLY | os.O_CREAT | os.O_EXCL)
            except FileExistsError:
                raise _refuse(f"run {self.run_id!r} already has a ledger", "exists") from None
            try:
                self._write(fd, line.encode() + b"\n")
                _fsync(fd)
            except BaseException:
                # A partial genesis would burn the run id: remove it, still locked.
                with contextlib.suppress(OSError):  # the original error is what matters
                    os.unlink(run / weland_paths.LEDGER_FILE)
                raise
            finally:
                os.close(fd)
            _fsync_dir(run)
        return replay([line]), tokens

    def read(self, *, deadline: float | None = None) -> State:
        with _mapped_io(self.run_id):
            run = self._existing()
            with _locked(run / weland_paths.LEDGER_LOCK, exclusive=False, deadline=self._deadline(deadline)):
                return self._load(run)

    def append(self, actor: str, op: str, data: Any, *, deadline: float | None = None,
               check: Callable[[State], None] | None = None) -> Applied:
        """Apply one op and append its lines. ``check`` sees the loaded state first (tokens)."""
        with _mapped_io(self.run_id):
            return self._append(actor, op, data, deadline, check)

    def _append(self, actor: str, op: str, data: Any, deadline: float | None,
                check: Callable[[State], None] | None) -> Applied:
        run = self._existing()
        with _locked(run / weland_paths.LEDGER_LOCK, exclusive=True, deadline=self._deadline(deadline)):
            state = self._load(run)
            if check is not None:
                check(state)
            applied = apply(state, actor, op, data, at=self.clock())
            payload = b"".join(line.encode() + b"\n" for line in applied.lines)
            fd = _open(run / weland_paths.LEDGER_FILE, os.O_WRONLY | os.O_APPEND)
            committed = failed = False
            try:
                try:
                    size = os.fstat(fd).st_size
                except BaseException:
                    failed = True
                    raise
                try:
                    self._write(fd, payload)
                    _fsync(fd)
                except BaseException:
                    failed = True
                    try:
                        os.ftruncate(fd, size)
                        _fsync(fd)
                    except OSError as cleanup:  # keep the original error; the ledger reads CORRUPT
                        logger.error("could not truncate the ledger of run %s back to %d bytes: %s",
                                     self.run_id, size, cleanup)
                    raise
                committed = True
            finally:
                try:
                    os.close(fd)
                except OSError as exc:
                    if committed:
                        # The lines are written and synced; a lane must not retry them.
                        logger.warning("ledger of run %s committed; closing its file failed: %s",
                                       self.run_id, exc)
                    elif failed:
                        # The append's own error is already propagating; keep it.
                        logger.warning("closing the ledger of run %s after a failed append: %s",
                                       self.run_id, exc)
                    else:
                        raise
            return applied


def record_check_result(project_root: str | Path, run_id: str, check_id: str, passed: bool) -> Applied:
    """Python only (FR-14): record the outcome of an outcome check Python ran itself."""
    return Ledger(project_root, run_id).append("python", "check.result", {"id": check_id, "passed": passed})


def record_slice_gate(project_root: str | Path, run_id: str, slice_id: str, passed: bool, summary: str) -> Applied:
    """Python only (FR-14): record the gate result Python computed for a slice."""
    return Ledger(project_root, run_id).append(
        "python", "slice.gate", {"id": slice_id, "passed": passed, "summary": summary})


def verify_token(state: State, token: Any, lane: str | None) -> bool:
    """Whether ``token`` is ``lane``'s token in this run (any lane's when ``lane`` is None)."""
    if type(token) is not str or not token:
        return False
    try:
        digest = token_hash(token)
    except UnicodeEncodeError:  # a lone surrogate is no one's token
        return False
    lanes = LANES if lane is None else (lane,)
    return any(hmac.compare_digest(digest, state.token_hashes.get(name, "")) for name in lanes)


# --------------------------------------------------------------------------- views


#: Model-authored text in entries, named by ``ledger_read`` and ``show`` as untrusted data.
UNTRUSTED_FIELDS = ("claim", "source.ref", "choice", "alternatives", "assumptions[].text",
                    "files", "covers", "command", "reason", "gate.summary")
#: Top-level text fields ``compact`` drops; the text inside ``source``,
#: ``assumptions`` and ``gate`` is dropped from them, keeping Python's fields.
_TEXT_KEYS = ("claim", "choice", "alternatives", "files", "covers", "command", "reason")


def entry_view(entry: Entry, *, compact: bool = False) -> dict[str, Any]:
    """An entry as plain data, with its ``entry`` kind (check, finding, ...) and ``last_seq``.

    An event keeps its own ``kind`` (approval, veto, escalation, resolution).
    """
    view = entry_to_plain(entry)
    view["entry"] = KINDS[entry.id[0]]
    view["last_seq"] = max(entry.history) if entry.history else 0
    if compact:
        view = {k: v for k, v in view.items() if k not in _TEXT_KEYS}
        if "source" in view:
            view["source"] = {"kind": view["source"]["kind"]}
        if "assumptions" in view:
            view["assumptions"] = [{"id": a["id"], "state": a["state"]} for a in view["assumptions"]]
        if view.get("gate") is not None:
            view["gate"] = {"passed": view["gate"]["passed"]}
    return view


def head(state: State) -> dict[str, Any]:
    return {"seq": state.head_seq, "hash": state.head_hash}


def appended(applied: Applied) -> dict[str, Any]:
    return {"ok": True, "appended": [{"seq": ln.seq, "id": ln.id, "op": ln.op} for ln in applied.lines],
            "head": head(applied.state)}


# --------------------------------------------------------------------------- rejection log


def log_rejection(run: Path, record: Mapping[str, Any], cap: int, *, deadline: float) -> bool:
    """Append one record to the run's rejection log unless it holds ``cap`` already (FR-18).

    Counting and writing happen under an exclusive lock on the log itself, taken
    by ``deadline`` (else BUSY), so concurrent refusals never pass the cap or
    interleave. Returns whether it wrote.
    """
    fd = _open(run / weland_paths.REJECTIONS_FILE, os.O_RDWR | os.O_CREAT | os.O_APPEND)
    try:
        _flock(fd, exclusive=True, deadline=deadline)
        count = _read_rejections(fd)["records"]
        if count >= cap:
            return False
        os.write(fd, json.dumps(dict(record), sort_keys=True, ensure_ascii=True).encode("ascii") + b"\n")
        return True
    finally:
        os.close(fd)


def _read_rejections(fd: int) -> dict[str, Any]:
    os.lseek(fd, 0, os.SEEK_SET)
    counts: dict[str, dict[str, int]] = {}
    records = malformed = 0
    for raw in _read_all(fd).split(b"\n"):
        if not raw:
            continue
        try:
            rec = json.loads(raw.decode("ascii"))
            tool, error = rec["tool"], rec["error"]
            if type(tool) is not str or type(error) is not str:
                raise ValueError
        except (ValueError, UnicodeError, KeyError, TypeError, RecursionError):
            malformed += 1
            continue
        records += 1
        lane = tool.removeprefix("ledger_")
        counts.setdefault(lane, {}).setdefault(error, 0)
        counts[lane][error] += 1
    return {"records": records, "malformed": malformed, "counts": counts}


def rejection_summary(run: Path, cap: int, *, deadline: float | None = None) -> dict[str, Any]:
    path = run / weland_paths.REJECTIONS_FILE
    if not path.exists() and not path.is_symlink():
        return {"records": 0, "malformed": 0, "counts": {}, "rejections_capped": False}
    fd = _open(path, os.O_RDONLY)
    try:
        if deadline is None:
            deadline = time.monotonic() + CLI_LOCK_TIMEOUT
        _flock(fd, exclusive=False, deadline=deadline)
        summary = _read_rejections(fd)
    finally:
        os.close(fd)
    summary["rejections_capped"] = summary["records"] >= cap
    return summary


# --------------------------------------------------------------------------- CLI


def _show(state: State, run: Path, deadline: float) -> dict[str, Any]:
    with _mapped_io(state.run_id):
        rejections = rejection_summary(run, state.max_rejections, deadline=deadline)
    return {
        "run_id": state.run_id, "head": head(state),
        "budgets": {k: getattr(state, k) for k in BUDGET_DEFAULTS},
        "checks": [{"id": c.id, "covers": c.covers, "command": list(c.command), "state": c.state}
                   for c in state.checks.values()],
        "entries": [entry_view(e) for e in state.entries()],
        "open_escalations": state.open_escalations(),
        "untrusted": list(UNTRUSTED_FIELDS),
        "rejections": rejections,
        "rejections_capped": rejections["rejections_capped"],
    }


def _parse_data(text: str) -> Any:
    try:
        return json.loads(text, object_pairs_hook=_no_duplicates, parse_constant=_no_constants)
    except (ValueError, RecursionError) as exc:
        raise LedgerError("INVALID", f"--data is not valid JSON: {exc}") from None


def _timeout(text: str) -> float:
    """``--lock-timeout``: a finite number of seconds, 0 or more."""
    try:
        value = float(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"not a number: {text!r}") from None
    if not math.isfinite(value) or value < 0:
        raise argparse.ArgumentTypeError("must be a finite number of seconds, 0 or more")
    return value


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="ledger.py", description="A Weland run's ledger: init, show, lead ops.")
    parser.add_argument("verb", choices=("init", "show", *LEAD_OPS))
    parser.add_argument("--project-root", required=True)
    parser.add_argument("--run", required=True)
    parser.add_argument("--data", default="{}")
    parser.add_argument("--lock-timeout", type=_timeout, default=CLI_LOCK_TIMEOUT)
    args = parser.parse_args(argv)
    ledger = Ledger(args.project_root, args.run, lock_timeout=args.lock_timeout)
    try:
        data = _parse_data(args.data)
        if args.verb == "init":
            if not isinstance(data, dict) or set(data) - {"checks"}:
                raise _refuse("init takes {\"checks\": [{\"covers\", \"command\"}]}", "schema")
            state, tokens = ledger.init(data.get("checks", []))
            out: dict[str, Any] = {"ok": True, "run_id": state.run_id, "head": head(state), "tokens": tokens,
                                   "checks": [{"id": c.id, "covers": c.covers, "command": list(c.command)}
                                              for c in state.checks.values()]}
        elif args.verb == "show":
            deadline = time.monotonic() + args.lock_timeout
            state = ledger.read(deadline=deadline)
            out = _show(state, ledger._dir(), deadline)
        else:
            out = appended(ledger.append("lead", args.verb, data))
    except LedgerError as exc:
        print(json.dumps(exc.to_json(), indent=2))
        return EXIT_CODES[exc.code]
    print(json.dumps(out, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
