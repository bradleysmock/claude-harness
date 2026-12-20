"""Ticket 0098 FR-10 — flows read the server's promotion verdict, never recompute it."""
from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BUILD = (ROOT / "context" / "flows" / "build-ticket.md").read_text(encoding="utf-8")
GATE = (ROOT / "commands" / "gate.md").read_text(encoding="utf-8")
REF = (ROOT / "context" / "harness-reference.md").read_text(encoding="utf-8")


def test_build_and_gate_do_not_import_the_policy_module() -> None:
    for text in (BUILD, GATE):
        assert "gates.policy" not in text
        assert "evaluate_promotion(" not in text
        assert "verdict." not in text


def test_build_branches_on_promotion_outcome() -> None:
    assert 'promotion.outcome == "promote"' in BUILD
    assert 'promotion.outcome == "block"' in BUILD
    assert "no `promotion`" in BUILD


def test_pause_halt_and_step_7a_read_promotion() -> None:
    halt = BUILD[BUILD.index("**Policy pause halt (ticket 0074).**"):]
    assert "promotion.outcome" in halt.split("\n", 1)[0]
    assert "promotion.blocking_gates" in halt and "promotion.reasons" in halt
    step7a = BUILD[BUILD.index("### Step 7a"):BUILD.index("### Step 7b")]
    assert "promotion.outcome" in step7a


def test_gate_reads_promotion_and_reports_scoped_runs_incomplete() -> None:
    assert "without `promotion` as `block`" in GATE
    assert "incomplete" in GATE


def test_reference_names_r_m_t_and_the_limit() -> None:
    section = REF[REF.index("### Trusted grading configuration (ticket 0098)"):]
    for needle in ("**R**", "**M**", "**T**", "promotion", "started inside a ticket worktree"):
        assert needle in section


def test_unrepairable_blocks_halt_instead_of_repairing() -> None:
    assert "A block no code edit can fix" in BUILD
    assert "untrusted configuration" in BUILD


def test_gate_reports_incomplete_only_when_every_block_is_a_skip() -> None:
    assert "never makes the run non-zero. One section" not in GATE
    assert "If **every** blocking gate is a scope skip" in GATE
    assert "sarif_optin_enabled(T)" in GATE


def test_halt_rule_names_exact_code_and_untrusted_first() -> None:
    assert '`code` is exactly `"CONFIG_ERROR"`' in BUILD
    assert "**Untrusted runs.**" in GATE
