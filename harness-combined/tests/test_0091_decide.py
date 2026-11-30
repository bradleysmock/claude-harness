"""Ticket 0091: the pure decision table (FR-1, FR-3, FR-8, FR-9)."""
from __future__ import annotations

import pytest

from lib import review_loop as rl
from lib.review_loop import Action


def _round(*, blocking=False, minor=0, returned=(), content="c1") -> dict:
    return {
        "type": "round", "blocking": blocking, "clean": not blocking and not minor,
        "returned": list(returned), "snapshot": {"design": content},
        "findings": [], "still": [], "resolved": [],
    }


def _facts(**kwargs) -> rl.Facts:
    base = {"dirty": False, "content": "c1", "accepted_current": False, "latest_current": True}
    return rl.Facts(**{**base, **kwargs})


def _decide(events, max_rounds=6, **kwargs):
    return rl.decide(events, _facts(**kwargs), max_rounds)


def test_dirty_wins_over_everything() -> None:
    assert _decide([_round()], dirty=True).action is Action.COMMIT_FIRST


def test_no_round_means_review() -> None:
    assert _decide([]).action is Action.REVIEW


def test_accepted_content_is_ready() -> None:
    assert _decide([{"type": "accept"}], accepted_current=True).action is Action.READY


def test_acceptance_of_other_content_asks_for_review() -> None:
    assert _decide([_round(), {"type": "accept"}]).action is Action.REVIEW


def test_clean_and_current_is_ready() -> None:
    assert _decide([_round()]).action is Action.READY


def test_minor_fix_gets_a_verification_round() -> None:
    assert _decide([_round(minor=1)], latest_current=False).action is Action.REVIEW


def test_blocking_unchanged_repairs_twice_then_escalates() -> None:
    events = [_round(blocking=True)]
    assert _decide(events).action is Action.REPAIR
    events.append({"type": "repair", "content": "c1"})
    assert _decide(events).action is Action.REPAIR
    events.append({"type": "repair", "content": "c1"})
    decision = _decide(events)
    assert (decision.action, decision.cause) == (Action.ESCALATE, "unchanged")


def test_blocking_and_changed_is_reviewed() -> None:
    assert _decide([_round(blocking=True)], latest_current=False).action is Action.REVIEW


def test_cap_after_max_consecutive_blocking_rounds() -> None:
    events = [_round(blocking=True)] * 6
    decision = _decide(events, latest_current=False)
    assert (decision.action, decision.cause) == (Action.ESCALATE, "cap")
    assert _decide(events[:5], latest_current=False).action is Action.REVIEW


def test_cap_instead_of_review_without_a_clean_round() -> None:
    events = [_round(minor=1)] * 3
    decision = _decide(events, max_rounds=3, latest_current=False)
    assert (decision.action, decision.cause) == (Action.ESCALATE, "cap")
    assert _decide(events, max_rounds=3).action is Action.READY
    assert _decide([*events, _round()], max_rounds=3, latest_current=False).action is Action.REVIEW


def test_returned_finding_escalates_but_still_present_does_not() -> None:
    decision = _decide([_round(blocking=True, returned=["F1"])])
    assert (decision.action, decision.cause) == (Action.ESCALATE, "recurrence")
    assert _decide([_round(blocking=True)]).action is Action.REPAIR


def test_two_rejected_records_escalate_and_a_round_resets() -> None:
    rejected = {"type": "rejected"}
    assert _decide([rejected]).action is Action.REVIEW
    decision = _decide([rejected, rejected])
    assert (decision.action, decision.cause) == (Action.ESCALATE, "rejected")
    assert _decide([rejected, _round(), rejected]).action is Action.READY


@pytest.mark.parametrize("reset", [{"type": "grant", "by": "lead"}, {"type": "accept"}])
def test_grant_or_acceptance_resets_counts(reset) -> None:
    events = [{"type": "rejected"}, {"type": "rejected"}, reset]
    assert _decide(events).action is Action.REVIEW


def test_grant_then_blocking_round_gives_repair() -> None:
    events = [_round(blocking=True, returned=["F1"])] * 6 + [{"type": "grant", "by": "lead"}]
    assert _decide(events).action is Action.REPAIR
    assert _decide([*events, _round(blocking=True)]).action is Action.REPAIR


@pytest.mark.parametrize("reset", [{"type": "grant", "by": "lead"}, {"type": "accept"}])
def test_grant_or_acceptance_resets_the_unchanged_repair_count(reset) -> None:
    repair = {"type": "repair", "content": "c1"}
    events = [_round(blocking=True), repair, repair]
    assert _decide(events).cause == "unchanged"
    after = [*events, reset, _round(blocking=True)]
    assert _decide(after).action is Action.REPAIR
