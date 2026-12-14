"""Separate infrastructure failures from task failures (FR-9).

A run that never gave the harness a fair chance — the container did not start,
the API was overloaded or rate-limited, auth failed, the grader crashed — says
nothing about the harness and must not count against it.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

_INFRA_PATTERNS = re.compile(
    r"rate[ _-]?limit|429|overloaded|529|5\d\d (?:internal|bad gateway|service unavailable)"
    r"|api error: 5\d\d|connection (?:refused|reset|error)|econnreset|etimedout"
    r"|authentication|invalid api key|oauth|credit balance|usage limit",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class StepOutcome:
    """What one agent step reported back."""

    exit_code: int
    cost_usd: float = 0.0
    is_error: bool = False
    subtype: str | None = None
    result_text: str = ""
    model: str | None = None
    session_id: str | None = None
    timed_out: bool = False
    parse_error: bool = False


def infra_reason(outcome: StepOutcome) -> str | None:
    """Return why this step is an infrastructure failure, or None if it is not.

    A timeout is a task failure: the harness chose to spend that long.
    A budget stop is reported separately by the runner, not here.
    """
    if outcome.timed_out:
        return None
    if outcome.exit_code == 125 or outcome.exit_code == 126 or outcome.exit_code == 127:
        return f"container could not run the agent (exit {outcome.exit_code})"
    if outcome.parse_error:
        return "agent produced no parseable result"
    if outcome.is_error and _INFRA_PATTERNS.search(outcome.result_text or ""):
        return f"API failure: {outcome.result_text.strip()[:200]}"
    return None


def grader_infra_reason(exit_code: int, output: str) -> str | None:
    """Graders exit 0 (pass) or 1 (fail); anything else means the grader broke."""
    if exit_code in (0, 1):
        return None
    return f"grader error (exit {exit_code}): {output.strip()[-300:]}"
