"""Ticket 0108 FR-1, FR-2, FR-9: the rules for the ledger's `branch` lines."""
from __future__ import annotations

import pytest

from lib import ledger_events as le
from lib import ticket


def claim(n: int, slug: str, **extra: object) -> dict:
    return {"event": "claim", "number": n, "slug": slug, **extra}


def branch(n: int, name: str) -> dict:
    return {"event": "branch", "number": n, "branch": name}


def test_a_branch_line_after_its_claim_adopts_the_branch() -> None:
    records = [claim(85, "design"), branch(85, "ticket/0085-impl")]
    assert le.adopted_branches(records) == {85: ["ticket/0085-impl"]}
    assert le.ticket_branches(records, 85) == ["ticket/0085-impl", "ticket/0085-design"]
    assert le.ticket_for_branch(records, "ticket/0085-impl") == "0085-design"


def test_a_line_before_any_claim_adopts_nothing() -> None:
    records = [branch(85, "ticket/0085-impl"), claim(85, "design")]
    assert le.adopted_branches(records) == {}
    assert le.ticket_for_branch(records, "ticket/0085-impl") is None


def test_a_line_without_a_claim_adopts_nothing() -> None:
    assert le.adopted_branches([branch(85, "ticket/0085-impl")]) == {}
    assert le.ticket_branches([branch(85, "ticket/0085-impl")], 85) == []


def test_the_branch_must_carry_the_number() -> None:
    records = [claim(85, "design"), branch(85, "ticket/0086-impl"), branch(85, "ticket/85-impl"),
               branch(85, "feature/0085-impl")]
    assert le.adopted_branches(records) == {}


def test_the_claims_own_branch_is_not_adopted() -> None:
    records = [claim(85, "design"), branch(85, "ticket/0085-design"),
               claim(86, "x", branch="ticket/0086-custom"), branch(86, "ticket/0086-custom")]
    assert le.adopted_branches(records) == {}


def test_malformed_lines_are_ignored() -> None:
    records = [
        claim(85, "design"),
        {"event": "branch", "number": "85", "branch": "ticket/0085-a"},
        {"event": "branch", "number": 85},
        {"event": "branch", "number": 85, "branch": 7},
        branch(85, "ticket/0085-"),
        branch(85, "ticket/0085-.hidden"),
        branch(85, "ticket/0085-a..b"),
        branch(85, "ticket/0085-a/b"),
    ]
    assert le.adopted_branches(records) == {}


def test_duplicates_are_listed_once_in_ledger_order() -> None:
    records = [claim(85, "design"), branch(85, "ticket/0085-b"), branch(85, "ticket/0085-a"),
               branch(85, "ticket/0085-b")]
    assert le.adopted_branches(records) == {85: ["ticket/0085-b", "ticket/0085-a"]}
    assert le.ticket_branches(records, 85) == ["ticket/0085-a", "ticket/0085-b", "ticket/0085-design"]


def test_only_the_latest_claims_adoptions_count() -> None:
    records = [claim(85, "old"), branch(85, "ticket/0085-impl"), claim(85, "new"),
               branch(85, "ticket/0085-old")]
    assert le.adopted_branches(records) == {85: ["ticket/0085-old"]}
    assert le.ticket_for_branch(records, "ticket/0085-impl") is None
    assert le.ticket_for_branch(records, "ticket/0085-old") == "0085-new"
    later = [claim(85, "a"), branch(85, "ticket/0085-b"), claim(85, "b")]
    assert le.adopted_branches(later) == {}  # a later claim's own branch is never adopted


def test_closed_tickets_map_no_branch_until_reopened() -> None:
    base = [claim(85, "design"), branch(85, "ticket/0085-impl")]
    for terminal in ("delivered", "cancelled", "abandoned"):
        records = [*base, {"event": terminal, "number": 85}]
        assert not le.is_open(records, 85)
        assert le.ticket_for_branch(records, "ticket/0085-impl") is None
        assert le.adopted_branches(records) == {85: ["ticket/0085-impl"]}
        reopened = [*records, {"event": "reopened", "number": 85}]
        assert le.is_open(reopened, 85)
        assert le.ticket_for_branch(reopened, "ticket/0085-impl") == "0085-design"
    assert le.is_open(base, 85)
    assert not le.is_open(base, 99)


def test_full_slug_names_the_latest_claim() -> None:
    records = [claim(85, "old"), claim(85, "new")]
    assert le.full_slug(records, 85) == "0085-new"
    assert le.full_slug(records, 99) is None


def test_a_branch_line_holds_no_number() -> None:
    records = [claim(3, "a"), branch(9, "ticket/0009-x")]
    assert ticket._next_number(records) == 4


@pytest.mark.parametrize("slug", ["../x", "a/b", ".hidden", "x..y", ""])
def test_a_hostile_ledger_slug_names_no_ticket(slug: str) -> None:
    records = [{"event": "claim", "number": 7, "slug": slug, "branch": "ticket/0007-ok"},
               {"event": "branch", "number": 7, "branch": "ticket/0007-impl"}]
    assert le.full_slug(records, 7) is None
    assert le.ticket_for_branch(records, "ticket/0007-impl") is None


@pytest.mark.parametrize("ident", ["0001-a", "0001-a.b", "0001-_x", "0001-.x", "0001-a/b",
                                   "0001-a..b", "0001-", "001-a", "0001-a b", "0001-ü"])
def test_the_copied_pattern_agrees_with_check_ident(ident: str) -> None:
    from lib.storage.base import InvalidIdentifier, check_ident
    try:
        check_ident(ident)
        accepted = True
    except InvalidIdentifier:
        accepted = False
    assert le._valid(ident) is accepted
