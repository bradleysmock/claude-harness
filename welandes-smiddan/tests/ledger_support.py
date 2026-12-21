"""Weland-owned helpers for the ledger tests (ticket 0100)."""

from __future__ import annotations

import itertools
from pathlib import Path
from typing import Any

from lib import ledger as L

CHECKS = [{"covers": "the exit scenario", "command": ["python3", "-m", "pytest", "-q"]}]


def clock() -> Any:
    """A deterministic clock: one ISO second per call."""
    counter = itertools.count()
    return lambda: f"2026-12-20T00:00:{next(counter) % 60:02d}+00:00"


def new_run(root: Path, run_id: str = "r1", **kwargs: Any) -> tuple[L.Ledger, dict[str, str]]:
    led = L.Ledger(root, run_id, clock=clock(), **kwargs)
    _, tokens = led.init(list(CHECKS))
    return led, tokens


def ledger_path(root: Path, run_id: str = "r1") -> Path:
    return root / ".weland" / "runs" / run_id / "ledger.jsonl"


def finding(led: L.Ledger, actor: str = "research", claim: str = "x is y") -> str:
    data = {"claim": claim, "source": {"kind": "file", "ref": "a.py:1"}, "confidence": "high"}
    return led.append(actor, "finding.add", data).lines[0].id


def decision(led: L.Ledger, depends_on: list[str], *, assumptions: list[str] | None = None,
             reversibility: str = "easy", **extra: Any) -> L.Applied:
    data = {"choice": "use x", "alternatives": ["use z"], "depends_on": depends_on,
            "assumptions": assumptions or [], "reversibility": reversibility, **extra}
    return led.append("design", "decision.propose", data)


def settled(led: L.Ledger, depends_on: list[str]) -> str:
    did = decision(led, depends_on).lines[0].id
    led.append("design", "decision.settle", {"id": did})
    return did


def slice_of(led: L.Ledger, decisions: list[str]) -> str:
    return led.append("build", "slice.add", {"implements": decisions, "files": ["a.py"]}).lines[0].id


def ops(applied: L.Applied) -> list[tuple[str, str, str]]:
    return [(ln.actor, ln.op, ln.id) for ln in applied.lines]
