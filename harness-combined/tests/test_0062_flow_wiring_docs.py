"""Content-verification for build-ticket.md's per-round reporting (ticket 0062).

Ticket 0091 moved finding identity into the review loop's record: the flow
announces `record`'s own fixed/persisted/new summary instead of reconciling
hidden markers.
"""
from pathlib import Path

ROOT = Path(__file__).parent.parent
REFERENCE = ROOT / "context" / "harness-reference.md"
BUILD_TICKET_FLOW = ROOT / "context" / "flows" / "build-ticket.md"


def test_build_step7_follows_the_review_loop() -> None:
    text = BUILD_TICKET_FLOW.read_text()
    step7 = text[text.index("## Step 7 —") : text.index("### Step 7a")]
    assert 'harness-reference "Review Loop"' in step7


def test_round_summary_line_comes_from_record() -> None:
    text = REFERENCE.read_text()
    loop = text[text.index("## Review Loop") : text.index("## Multi-Agent Critique")]
    assert "Round N: F fixed, P persisted, N new BLOCKER/MAJOR." in loop
    assert loop.index("Round N: F fixed") < loop.index("Go back to step 1")
