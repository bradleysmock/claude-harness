"""Content-verification for the incremental review's wiring (ticket 0067).

Ticket 0091 moved the brief into `lib/review_loop.py`; the flow passes on what
the helper prints.
"""
from __future__ import annotations

from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent
_BUILD = (_ROOT / "context" / "flows" / "build-ticket.md").read_text(encoding="utf-8")


def _section(doc: str, start_marker: str, end_marker: str) -> str:
    start = doc.index(start_marker)
    end = doc.index(end_marker, start + len(start_marker))
    return doc[start:end]


def test_step_7_passes_the_helpers_brief_to_the_critic() -> None:
    step_7 = _section(_BUILD, "## Step 7 —", "### Step 7a")
    assert "the printed `brief` verbatim" in step_7


def test_step_7a_checks_the_repairs_own_diff_not_main() -> None:
    step_7a = _section(_BUILD, "### Step 7a", "### Step 7b")
    assert "never a diff against `main`" in step_7a


def test_step_7_round_1_spawn_has_no_incremental_marker() -> None:
    step_7 = _section(_BUILD, "## Step 7 —", "### Step 7a")
    assert "Mode: incremental" not in step_7
