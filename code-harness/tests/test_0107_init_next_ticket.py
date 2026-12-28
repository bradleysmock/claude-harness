"""Ticket 0107: `/init` writes no `NEXT_TICKET`; numbers come from `claim` /
`next-number`, which count ledger claims, ticket branches and ticket directories."""
from __future__ import annotations

import re
from pathlib import Path

from lib.storage import migrate

ROOT = Path(__file__).resolve().parent.parent


def _init() -> str:
    return (ROOT / "commands" / "init.md").read_text(encoding="utf-8")


def _section(text: str, start: str, end: str) -> str:
    begin = text.index(start)
    return text[begin:text.index(end, begin)]


def test_init_has_no_step_that_writes_next_ticket() -> None:
    text = _init()
    assert not re.search(r"^### 3 —", text, re.MULTILINE)
    assert "Write `.tickets/NEXT_TICKET`" not in text


def test_the_remaining_step_labels_are_kept() -> None:
    text = _init()
    for heading in ("### 3a —", "### 4 —", "### 4a —", "### 4b —"):
        assert re.search(rf"^{re.escape(heading)}", text, re.MULTILINE), heading


def test_next_ticket_appears_only_as_a_stale_leftover_in_step_4a() -> None:
    text = _init()
    step_4a = _section(text, "### 4a —", "### 4b —")
    outside = text.replace(step_4a, "")
    assert "NEXT_TICKET" not in outside
    assert "NEXT_TICKET" in step_4a


def test_step_4a_says_where_numbers_come_from() -> None:
    step_4a = _section(_init(), "### 4a —", "### 4b —")
    lowered = step_4a.lower()
    assert "next-number" in step_4a and "claim" in step_4a
    assert "ticket/nnnn-*" in lowered and "ticket director" in lowered
    assert "no counter file" in lowered
    assert "stale" in lowered


def test_reference_listing_states_the_0103_rule() -> None:
    text = (ROOT / "context" / "harness-reference.md").read_text(encoding="utf-8")
    listing = next(line for line in text.splitlines() if line.startswith("# Next number"))
    assert "branch" in listing and "director" in listing


def test_a_leftover_next_ticket_is_not_an_unknown_file(tmp_path: Path) -> None:
    tickets = tmp_path / ".tickets"
    tickets.mkdir()
    (tickets / "NEXT_TICKET").write_text("0003\n", encoding="utf-8")
    assert migrate._unrecognized(tmp_path) == []
