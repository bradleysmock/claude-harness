"""Ticket 0104 FR-9: the reference documents the trusted layout and engine rule."""
from __future__ import annotations

from pathlib import Path

REF = (Path(__file__).resolve().parents[1] / "context" / "harness-reference.md").read_text(encoding="utf-8")


def test_reference_documents_the_trusted_layout() -> None:
    assert "**Trusted layout (ticket 0104).**" in REF
    assert "M's base branch tracks a manifest" in REF


def test_reference_documents_the_engine_rule_and_trusted_reads() -> None:
    assert "`gate_stamp.MIN_STAMP_ENGINE`" in REF
    assert "restart\n  the MCP server" in REF
    assert "`gate_stamp.pinned_for(trust)`" in REF
