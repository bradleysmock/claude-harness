"""
Content-verification tests for the critic agent's round contract (ticket 0044,
cap removed by ticket 0091): Round is caller-supplied, changes nothing about the
review, and has no cap.
"""
import re
from pathlib import Path

REPO = Path(__file__).parent.parent
CRITIC = REPO / "agents" / "critic.md"
BUILD_TICKET = REPO / "context" / "flows" / "build-ticket.md"


def _section(content: str, start: str, end: str | None = None) -> str:
    i = content.find(start)
    assert i >= 0, f"Section '{start}' not found"
    if end is None:
        return content[i:]
    j = content.find(end, i + len(start))
    return content[i:j] if j >= 0 else content[i:]


def test_critic_md_exists():
    assert CRITIC.exists(), "agents/critic.md must exist"


# --- FR-1: per-phase, caller-supplied round semantics ---

def test_round_is_caller_supplied():
    content = CRITIC.read_text()
    assert "caller-supplied" in content, \
        "critic.md must describe the Round parameter as caller-supplied"


def test_rounds_have_no_cap_and_belong_to_the_review_loop():
    content = CRITIC.read_text()
    assert "no cap on rounds" in content
    assert "lib/review_loop.py" in content
    assert "2 rounds" not in content


# --- FR-2: no round-conditional behavior instruction ---

def test_no_round_conditional_behavior_instruction():
    content = CRITIC.read_text()
    lower = content.lower()
    # The agent must explicitly disclaim any behavior change keyed on the round number.
    assert "do not alter" in lower and "round number" in lower, \
        "critic.md must instruct the agent not to alter its review based on the round number"
    # Guard against a resurfacing conditional directive keyed on a specific round,
    # e.g. "Round 2:" or "if round == 2" used as a behavior switch.
    assert not re.search(r"if\s+round\b", lower), \
        "critic.md must not contain an 'if round' behavior conditional"
    # Search the lowercased text and tolerate leading markdown markers (list/emphasis/
    # heading), so the capitalized label form — '- **Round 2:**', '## Round 3:' — is
    # caught, not just a bare 'round 2:' line.
    assert not re.search(r"^[\s#>*_-]*round\s+[23]\s*:", lower, re.MULTILINE), \
        "critic.md must not contain a per-round behavior directive like 'Round 2:'"


# --- FR-3: no unqualified cap; caller flow still documents rounds beyond 2 ---

def test_critic_md_has_no_unqualified_cap_claim():
    content = CRITIC.read_text().lower()
    assert "capped at 2" not in content, \
        "critic.md must not contain the unqualified 'capped at 2' claim"


def test_build_ticket_repairs_until_the_helper_says_ready():
    assert BUILD_TICKET.exists(), "context/flows/build-ticket.md must exist"
    content = BUILD_TICKET.read_text()
    assert "return to `next`" in _section(content, "### Step 7a", "### Step 7b")
    step7 = _section(content, "## Step 7 —", "### Step 7a")
    assert "until `next` says `ready`" in step7
