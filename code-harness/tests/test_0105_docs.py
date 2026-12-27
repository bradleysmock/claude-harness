"""Ticket 0105 FR-9: the flows and the reference describe retiring tests."""
from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def text(rel: str) -> str:
    return " ".join((ROOT / rel).read_text(encoding="utf-8").split())


def test_build_step_7b_shows_the_lead_and_reruns_the_gate() -> None:
    t = text("context/flows/build-ticket.md")
    assert "retire-tests" in t and "TEST_REMOVED" in t
    assert "only on the lead's instruction, never to get a build green" in t
    assert "re-run this gate so the stamp covers the retirements" in t


def test_the_batch_flow_retires_on_the_batch_branch() -> None:
    t = text("context/flows/autopilot-batch.md")
    assert "retirements for a batch go on the batch branch" in t
    assert "--branch batch/<lead-slug>" in t
    assert "the gate is re-run afterwards so the stamp matches" in t


def test_the_reference_states_the_limit() -> None:
    t = text("context/harness-reference.md")
    assert "retire-tests" in t and "retired_tests" in t and "retired_unused" in t
    assert "not a boundary against a build with a shell" in t
    assert "repoint its worktree's HEAD" in t
    assert "**re-run the gate**" in t
