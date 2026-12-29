"""The ledger's `branch` lines (ticket 0108). Pure; standard library only, so
the Stop hook can load it.

A line ``{"event": "branch", "number": N, "branch": "ticket/NNNN-<slug>"}``
adopts a ticket's further branch, such as an implementation branch after a
design branch, under the number's claim. It claims no number. It counts only
after a claim for the number, only under the number's latest claim, and never
for that claim's own branch.
"""
from __future__ import annotations

import re
from collections.abc import Iterable

_TERMINAL = ("delivered", "cancelled", "abandoned")
#: A full ticket slug, as `lib.storage.base.check_ident` accepts it.
_FULL = re.compile(r"\d{4}-[A-Za-z0-9_][A-Za-z0-9._-]*")


def _full(claim: dict) -> str:
    return f"{claim['number']:04d}-{claim.get('slug', '')}"


def _valid(full: str) -> bool:
    """Whether ``full`` is safe to join into a path, as check_ident requires."""
    return bool(_FULL.fullmatch(full)) and ".." not in full


def claim_branch(claim: dict) -> str:
    """The claim's own branch: its ``branch`` field, else ``ticket/<full slug>``
    (older and migrated claims lack the field). The one place it is derived."""
    return claim.get("branch") or f"ticket/{_full(claim)}"


_own_branch = claim_branch


def _adopts(line: dict, claim: dict) -> bool:
    name = line.get("branch")
    if not isinstance(name, str) or not name.startswith("ticket/"):
        return False
    rest = name.removeprefix("ticket/")
    return (rest.startswith(f"{line['number']:04d}-") and _valid(rest)
            and name != _own_branch(claim))


def _scan(records: Iterable[dict]) -> dict[int, tuple[dict, list[str]]]:
    """Each claimed number's latest claim and the branches adopted under it."""
    state: dict[int, tuple[dict, list[str]]] = {}
    for record in records:
        number = record.get("number")
        if not isinstance(number, int) or isinstance(number, bool):
            continue
        event = record.get("event")
        if event == "claim":
            state[number] = (record, [])  # a new claim starts with no adoptions
        elif event == "branch" and number in state:
            claim, adopted = state[number]
            if _adopts(record, claim) and record["branch"] not in adopted:
                adopted.append(record["branch"])
    return state


def adopted_branches(records: Iterable[dict]) -> dict[int, list[str]]:
    """Number to the branches adopted under its latest claim, in ledger order."""
    return {n: list(adopted) for n, (_, adopted) in _scan(records).items() if adopted}


def is_open(records: Iterable[dict], number: int) -> bool:
    """Whether ``number``'s last lifecycle event is a claim or a reopening."""
    last = None
    for record in records:
        if record.get("number") == number and record.get("event") in ("claim", "reopened",
                                                                       *_TERMINAL):
            last = record["event"]
    return last in ("claim", "reopened")


def full_slug(records: Iterable[dict], number: int) -> str | None:
    """``NNNN-<slug>`` of ``number``'s latest claim; None without one, or when
    the ledger's slug is not a valid identifier (it is joined into paths)."""
    found = _scan(records).get(number)
    if found is None:
        return None
    full = _full(found[0])
    return full if _valid(full) else None


def ticket_branches(records: Iterable[dict], number: int) -> list[str]:
    """The ticket's preference order: adopted branches, latest first, then the
    claim's own branch; ``[]`` without a claim."""
    return branches_by_number(records).get(number, [])


def branches_by_number(records: Iterable[dict]) -> dict[int, list[str]]:
    """Every claimed number's preference order, from one pass over the ledger."""
    return {n: [*reversed(adopted), _own_branch(claim)]
            for n, (claim, adopted) in _scan(records).items()}


def ticket_for_branch(records: Iterable[dict], branch: str) -> str | None:
    """The claim's full slug when ``branch`` is adopted by an open ticket."""
    listed = list(records)
    for number, (claim, adopted) in _scan(listed).items():
        if branch in adopted:
            full = _full(claim)
            return full if _valid(full) and is_open(listed, number) else None
    return None
