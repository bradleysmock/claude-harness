"""Ticket 0099 FR-11 — the flows gate right before review-ready and after a rebase."""
from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CALL = 'gate_run_on_dir("<project>", "auto", project_root, fail_fast=False)'


def _read(rel: str) -> str:
    return (ROOT / rel).read_text(encoding="utf-8")


def _section(text: str, start: str, end: str) -> str:
    return text[text.index(start):text.index(end, text.index(start))]


def test_build_gates_right_before_writing_review_ready() -> None:
    step = _section(_read("context/flows/build-ticket.md"), "### Step 7b — `ready`", "### Step 7b.5")
    assert CALL in step
    assert step.index(CALL) < step.index("control set XXXX status review-ready")
    assert "stamp_write_failed" in step and '"promote"' in step


def test_the_batch_writes_its_manifest_and_gates_before_review_ready() -> None:
    text = _read("context/flows/autopilot-batch.md")
    step1 = _section(text, "## Step 1", "## Step 2")
    assert "<project>/.harness/batch-members" in step1
    step3 = _section(text, "## Step 3", "## Step 4")
    ready = step3[step3.index("- **`ready`**"):]
    assert ready.index(CALL) < ready.index("`review-ready`")


def test_delivery_regates_after_a_rebase() -> None:
    step = _section(_read("context/flows/deliver-ticket.md"), "### Sub-step 2b-6", "## gh_guard")
    assert CALL in step and "deliver-commit` refuses" in step


def test_the_reference_documents_the_stamp_and_its_limits() -> None:
    section = _section(_read("context/harness-reference.md"), "### Gate stamps (ticket 0099)",
                       "### Data-driven promotion policy")
    for phrase in ("gate-stamps/", "stamp_write_failed", "stop-hooks/", "forge", "git gc",
                   "deliver-commit", "batch-members"):
        assert phrase in section, phrase
