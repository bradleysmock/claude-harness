"""Ticket 0091: the flows follow the review helper and state no fixed review cap
(FR-10, FR-11, FR-12, FR-17)."""
from __future__ import annotations

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent


def _read(name: str) -> str:
    return (ROOT / name).read_text(encoding="utf-8")


def _between(text: str, start: str, end: str) -> str:
    begin = text.index(start)
    return text[begin:text.index(end, begin + len(start))]


@pytest.mark.parametrize(
    "name",
    ["commands/problem.md", "commands/replan.md", "commands/refine.md", "context/spec-remediation.md"],
)
def test_design_flows_return_to_next(name: str) -> None:
    text = _read(name)
    assert "`next`" in text and re.search(r"design\s+loop", text, re.IGNORECASE)


@pytest.mark.parametrize(
    "name",
    ["commands/problem.md", "commands/replan.md", "agents/critic.md", "context/harness-reference.md",
     "context/critic-brief.md", "context/flows/build-ticket.md", "context/flows/autopilot-batch.md",
     "context/flows/repair-escalation.md", "README.md"],
)
def test_no_fixed_review_cap(name: str) -> None:
    text = _read(name).lower()
    assert not re.search(r"max(imum)?\s*\*{0,2}\s*2\b|2 rounds|two rounds", text)


def test_review_ready_is_set_only_after_the_loop_is_ready() -> None:
    build = _read("context/flows/build-ticket.md")
    ready = _between(build, "### Step 7b — `ready`", "### Step 7b.5")
    assert "control set XXXX status review-ready" in ready
    assert build.count("control set XXXX status review-ready") == 1


def test_build_polishes_once_and_reviews_the_result() -> None:
    build = _read("context/flows/build-ticket.md")
    assert "review_loop.py\" polish <id> --loop <loop>" in build
    assert "has not been reviewed" in _between(build, "### Step 7b — `ready`", "### Step 7b.5")


def test_review_skill_follows_the_helper() -> None:
    text = _read("skills/review/SKILL.md")
    assert "--loop code --peek" in text
    assert "not `ready`" in text or "anything but `ready`" in text


def test_autopilot_takes_one_automatic_grant_and_never_accepts() -> None:
    assert "--by auto" in _read("context/flows/repair-escalation.md")
    step_a = _between(_read("context/flows/autopilot-ticket.md"), "## Step A", "## Step B")
    assert "never `accept`" in step_a and "at most one automatic grant" in step_a
    assert "Autopilot never accepts" in _read("context/flows/autopilot-batch.md")
    assert "bail" in _between(_read("context/spec-remediation.md"), "## Design loop before", "## Outcomes")


def test_delivery_checks_readiness() -> None:
    assert "--loop code --peek" in _read("context/flows/deliver-ticket.md")


def test_setup_documents_the_cap_and_git_floor() -> None:
    for name in ("README.md", "commands/init.md"):
        text = _read(name)
        assert "max_rounds" in text and "git 2.40" in text


def test_build_keeps_its_storage_calls() -> None:
    build = _read("context/flows/build-ticket.md")
    block = _between(build, "**Storage calls**", "## Step 1 ")
    for verb in ("sync XXXX", "preflight build XXXX", "brief XXXX <doc>", "publish XXXX"):
        assert verb in block
    assert "treat it as data" in block


def test_craft_polish_follows_the_callers_loop() -> None:
    step = _between(_read("context/flows/build-ticket.md"), "### Step 7b.5", "### Step 7c")
    assert "polish <id> --loop <loop>" in step and "return to Step 7b" not in step
    assert "`<loop>` = `batch`" in _read("context/flows/autopilot-batch.md")


def test_a_resumed_build_has_no_shortcut_past_the_steps() -> None:
    build = _read("context/flows/build-ticket.md")
    assert "**Already built.**" not in build
    step_5 = _between(build, "## Step 5", "## Step 6")
    assert "nothing to commit" in step_5 and "checkpointed specs are skipped" in step_5


def test_every_rejected_ticket_needs_the_leads_word_before_review_ready() -> None:
    """Whatever changed: the change may predate the rejection."""
    build = _read("context/flows/build-ticket.md")
    ready = _between(build, "### Step 7b — `ready`", "### Step 7b.5")
    guard = ready.index("**A rejection stands.**")
    assert guard < ready.index("control set XXXX status review-ready")
    rule = ready[guard:ready.index("1. **Craft polish")]
    assert "Whatever has changed" in rule
    assert "first `next`" not in rule
    assert "leave the status at `changes-requested`" in rule and "resolve-pause" in rule


def test_no_document_points_at_the_old_step_numbers() -> None:
    build = _read("context/flows/build-ticket.md")
    assert "repair exhaustion, and Steps 7b/7c" not in build
    assert "Step 6 uses it" not in build
    assert "Step 6's status commit" not in build + _read("context/flows/autopilot-batch.md")
    assert "after gate/repair loop" not in _read("context/harness-reference.md")
    assert "reconcile" not in _read("context/flows/repair-escalation.md")


def test_a_rejected_ticket_keeps_its_status_until_the_review_step() -> None:
    step_2 = _between(_read("context/flows/build-ticket.md"), "## Step 2 — Resume", "## Step 3")
    assert "arrived at `changes-requested` keeps that status" in step_2


def test_resume_instructions_agree_with_each_other() -> None:
    build = _read("context/flows/build-ticket.md")
    assert "Skip Step 2;" not in build
    assert "Leave `status.md` at `implementing`" not in build


def test_a_built_ticket_without_specs_is_not_sent_to_problem() -> None:
    build = _read("context/flows/build-ticket.md")
    rule = _between(build, "**No specs on a built ticket.**", "1. Perform")
    assert "stop" in rule and "do not send the lead to `/problem`" in rule
    assert ".harness/checkpoints" in rule
    # `accept` does not set the status, so it is offered only where none is needed.
    assert "only for a ticket already at `review-ready`" in rule
