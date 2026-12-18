"""Ticket 0091: the strict report parser `record` uses (FR-6, FR-7)."""
from __future__ import annotations

import pytest

from gates.critic_finding_parser import ReportError, parse_review_report

_HEADER = "**BLOCKER** · Core / Dimension 8 · `lib/x.py:3`"


def _report(body: str, counts: str = "BLOCKER=0 MAJOR=0 MINOR=0 OBS=0") -> str:
    return f"Panels active: Core, Python\n\n{body}\n\nFindings: {counts}\n"


def test_parses_blocks_marks_and_recurrence() -> None:
    body = (
        f"Still: F1\nResolved: F2\n\n{_HEADER}\nRecurs: F3\nIt came back.\n\n"
        "**MINOR** · Python / Idioms\nUse a set."
    )
    report = parse_review_report(_report(body, "BLOCKER=1 MAJOR=0 MINOR=1 OBS=0"))
    assert report.panels == ("Core", "Python")
    assert (report.still, report.resolved) == (("F1",), ("F2",))
    assert [f.severity for f in report.findings] == ["BLOCKER", "MINOR"]
    assert report.findings[0].recurs == ("F3",)
    assert report.findings[0].text == "It came back."


def test_fenced_and_quoted_text_is_ignored() -> None:
    body = f"```\n{_HEADER}\nStill: F1\n```\n> Resolved: F2\n> {_HEADER}\n~~~~\nStill: F9\n~~~~"
    report = parse_review_report(_report(body))
    assert report.findings == () and report.still == () and report.resolved == ()


@pytest.mark.parametrize(
    "text",
    [
        "No findings.\nFindings: BLOCKER=0 MAJOR=0 MINOR=0 OBS=0",  # no panels line
        "Panels active: Core\nNo findings.",  # no count line
        _report(_HEADER + "\nbad", "BLOCKER=0 MAJOR=0 MINOR=0 OBS=0"),  # count mismatch
        _report("**BLOCKER-1 — title** · Core", "BLOCKER=1 MAJOR=0 MINOR=0 OBS=0"),
        _report("### **MAJOR** · Core\nx"),
        _report("- **MAJOR** · Core\nx"),
        _report("**major** · Core\nx"),
        _report("Still F1"),
        _report("Resolved: one"),
        _report("Recurs: F1"),  # outside a finding block
        _report("**MINOR** · Core\nRecurs: F1", "BLOCKER=0 MAJOR=0 MINOR=1 OBS=0"),
        _report("```\nunclosed"),
        _report("x") + "trailing prose\n",
    ],
)
def test_rejects(text: str) -> None:
    with pytest.raises(ReportError):
        parse_review_report(text)


@pytest.mark.parametrize(("version", "flagged"), [("git version 2.39.1", True), ("git version 2.40.0", False)])
def test_doctor_requires_git_2_40(monkeypatch, version: str, flagged: bool) -> None:
    from gates import doctor

    monkeypatch.setattr(
        doctor, "_probe_tool",
        lambda name: doctor.ToolResult(name, doctor.ToolStatus.FOUND, version, None),
    )
    assert (doctor._probe_git() is not None) is flagged
