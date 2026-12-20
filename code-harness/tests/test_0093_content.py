"""Ticket 0093, FR-11: every build path routes a failing frozen-net gate to the pause halt."""
from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FLOWS = ROOT / "context" / "flows"


def read(name: str) -> str:
    return (FLOWS / name).read_text(encoding="utf-8")


def section(text: str, start: str, end: str) -> str:
    return text[text.index(start):text.index(end, text.index(start))]


def test_step_4f_checks_frozen_net_before_the_outcome() -> None:
    step = section(read("build-ticket.md"), "**f. Integration gate", "**g. Checkpoint")
    assert step.index("failing `frozen-net` result") < step.index('`promotion.outcome == "promote"`')
    assert "never repaired" in step
    assert "If a re-run has a failing `frozen-net` result" in step


def test_pause_halt_prints_errors_and_every_remedy() -> None:
    halt = section(read("build-ticket.md"), "**Policy pause halt", "**g. Checkpoint")
    for code in ("FROZEN_NET_CHANGED", "FROZEN_NET_MISSING", "FROZEN_NET_MANIFEST_CHANGED",
                 "FROZEN_NET_STALE_BASE", "TOOL_ERROR"):
        assert code in halt
    assert "REMEDIES" in halt and "message" in halt


def test_step_7a_and_polish_halt_on_frozen_net() -> None:
    build = read("build-ticket.md")
    step7a = section(build, "### Step 7a", "### Step 7b")
    assert "failing `frozen-net` result" in step7a and "policy pause halt" in step7a
    polish = section(build, "### Step 7b.5", "### Step 7c")
    assert "failing `frozen-net` result is not a polish rejection" in polish
    assert "never revert" in polish


def test_repair_escalation_never_repairs_or_rewrites_a_net() -> None:
    text = read("repair-escalation.md")
    preamble = text[:text.index("## Phase 1")]
    assert "frozen-net" in preamble and "policy pause halt" in preamble
    phase2 = text[text.index("## Phase 2"):]
    assert "never a frozen net file or manifest" in phase2


def test_autopilot_and_reference_name_the_gate() -> None:
    assert "frozen-net" in read("autopilot-ticket.md")
    reference = (ROOT / "context" / "harness-reference.md").read_text(encoding="utf-8")
    assert "`secrets`, then `frozen-net`" in reference
    for code in ("FROZEN_NET_CHANGED", "FROZEN_NET_MISSING", "FROZEN_NET_MANIFEST_CHANGED",
                 "FROZEN_NET_STALE_BASE"):
        assert code in reference
