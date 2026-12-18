"""Parse critic prose into :class:`~gates.finding.Finding` objects (ticket 0031).

The critic emits findings as::

    **SEVERITY** · <Panel> / <Dimension> · `<file>:<line>`

    <finding body paragraph>

``SEVERITY`` is one of ``BLOCKER``/``MAJOR``/``MINOR``/``OBS``. The ``file:line``
token may appear anywhere in the header (including mid-sentence). A finding with no
``file:line`` — or one whose file escapes the worktree — is *not dropped*; it
degrades to a top-level fallback marker (``file=''``, ``line=None``) so the
orchestrator still posts it as a top-level PR comment. ``code`` is left empty; the
critic dedup key is ``file:line:severity:code`` (stable across non-deterministic
prose), so an empty code is deliberate and consistent.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from pathlib import Path

from gates.finding import Finding, validate_finding

logger = logging.getLogger(__name__)

#: Header line: starts with a bold severity tier.
_HEADER_RE = re.compile(r"^\*\*(?P<sev>BLOCKER|MAJOR|MINOR|OBS)\*\*")

#: First ``file:line`` backtick token anywhere in the header line.
_FILELINE_RE = re.compile(r"`(?P<file>[^:`]+):(?P<line>\d+)`")

_SEVERITIES = frozenset({"BLOCKER", "MAJOR", "MINOR", "OBS"})

#: A Finding Table data row: ``| ID | Severity | Panel | Dimension | Location | Finding |``.
_TABLE_ROW_RE = re.compile(r"^\|(?P<cells>.+)\|\s*$")


def parse_critic_findings(text: str, worktree_root: Path) -> list[Finding]:
    """Parse critic ``text`` into findings, preserving source order.

    Two shapes are supported. When a ``## Finding Table`` is present (the
    ``critique`` skill's ``CRITIQUE.md`` format), *all* severities including
    MINOR/OBS are read from that table — the authoritative punch list. Otherwise
    the ``**SEVERITY** · … · file:line`` block grammar (the ``critic-brief.md``
    format) is used. ``worktree_root`` is resolved once for containment checks.
    Never raises on malformed prose.
    """
    root = Path(worktree_root).resolve()
    table = _parse_finding_table(text, root)
    if table is not None:
        return table
    return _parse_header_blocks(text, root)


def _finalize(file_: str, line_: int | None, severity: str, code: str, message: str, root: Path) -> Finding:
    """Build a Finding, downgrading to a top-level fallback if the file escapes root.

    ``code`` carries the finding's Panel/Dimension classification. The critic dedup
    key is ``file:line:severity:code``, so this discriminates two distinct findings
    that share an anchor and severity (e.g. a Security and a Performance concern on
    the same line) without keying on non-deterministic prose. Panel/Dimension is a
    stable, structural label produced by the panel machinery, not free text.
    """
    if file_:
        probe = Finding(file=file_, line=line_, severity=severity, code=code, message=message)
        if not validate_finding(probe, root):
            logger.warning("critic finding file escapes worktree; using top-level fallback: %s", file_)
            file_, line_ = "", None
    return Finding(file=file_, line=line_, severity=severity, code=code, message=message)


def _parse_finding_table(text: str, root: Path) -> list[Finding] | None:
    """Parse the ``## Finding Table`` rows, or return ``None`` if no table is present."""
    lines = text.splitlines()
    in_table = False
    findings: list[Finding] = []
    saw_table = False
    for raw in lines:
        stripped = raw.strip()
        if stripped.lower().startswith("## finding table"):
            in_table = True
            continue
        if in_table and stripped.startswith("## "):
            break  # next section ends the table
        if not in_table:
            continue
        row = _TABLE_ROW_RE.match(raw.strip())
        if row is None:
            continue
        cells = [c.strip() for c in row.group("cells").split("|")]
        if len(cells) < 6:
            continue
        severity = cells[1].upper()
        if severity not in _SEVERITIES:
            continue  # header row, separator row, or a non-finding row
        saw_table = True
        panel, dimension, location, message = cells[2], cells[3], cells[4], cells[5]
        code = f"{panel} / {dimension}".strip(" /")
        file_, line_ = "", None
        fm = _FILELINE_RE.search(location)
        if fm is not None:
            file_, line_ = fm.group("file").strip(), int(fm.group("line"))
        findings.append(_finalize(file_, line_, severity, code, message, root))
    return findings if saw_table else None


def _parse_header_blocks(text: str, root: Path) -> list[Finding]:
    """Parse the ``**SEVERITY** · … · file:line`` block grammar (critic-brief format)."""
    lines = text.splitlines()
    findings: list[Finding] = []
    i, n = 0, len(lines)
    while i < n:
        header = _HEADER_RE.match(lines[i])
        if header is None:
            i += 1
            continue
        severity = header.group("sev")

        file_ = ""
        line_: int | None = None
        fm = _FILELINE_RE.search(lines[i])
        if fm is not None:
            file_ = fm.group("file").strip()
            line_ = int(fm.group("line"))

        # The middle `·`-delimited segment(s) carry the Panel/Dimension label; use
        # it as the dedup discriminator (deterministic, unlike the prose body).
        segments = [s.strip() for s in lines[i].split("·")]
        code = " · ".join(seg for seg in segments[1:-1] if seg) if len(segments) >= 3 else ""

        # Body runs from the next line up to the following header (or EOF).
        j = i + 1
        body: list[str] = []
        while j < n and _HEADER_RE.match(lines[j]) is None:
            body.append(lines[j])
            j += 1
        message = "\n".join(body).strip()

        findings.append(_finalize(file_, line_, severity, code, message, root))
        i = j
    return findings


# ── strict entry point (ticket 0091) ───────────────────────────────────────
# `lib/review_loop.py record` derives a ticket's state from a report, so unlike
# `parse_critic_findings` this never guesses: anything it cannot read raises.

_PANELS_RE = re.compile(r"^Panels active: (?P<names>.+)$")
_COUNTS_RE = re.compile(
    r"^Findings: BLOCKER=(\d+) MAJOR=(\d+) MINOR=(\d+) OBS=(\d+)$"
)
_STRICT_HEADER_RE = re.compile(r"^\*\*(?P<sev>BLOCKER|MAJOR|MINOR|OBS)\*\* · (?P<rest>\S.*)$")
#: Anything that reads as a finding header and therefore must be exactly one.
_HEADERISH_RE = re.compile(
    r"^\s*(?:[-*+]\s+|\d+\.\s+|#+\s*)?\*\*\s*(?:BLOCKER|MAJOR|MINOR|OBS)\b", re.IGNORECASE
)
_MARKISH_RE = re.compile(r"^\s*(?:[-*+]\s+)?\**(?:Still|Resolved|Recurs)\b\**\s*(?::|F\d)")
_MARK_RE = re.compile(r"^(?P<kind>Still|Resolved|Recurs): (?P<id>F\d+)$")
_FENCE_RE = re.compile(r"^\s*(?P<fence>`{3,}|~{3,})")
_SEVERITY_ORDER = ("BLOCKER", "MAJOR", "MINOR", "OBS")


class ReportError(ValueError):
    """A critic report that cannot be recorded."""


@dataclass(frozen=True)
class ReportFinding:
    severity: str
    header: str
    label: str
    text: str
    recurs: tuple[str, ...]


@dataclass(frozen=True)
class ReviewReport:
    panels: tuple[str, ...]
    findings: tuple[ReportFinding, ...]
    still: tuple[str, ...]
    resolved: tuple[str, ...]


def _unfenced(lines: list[str]) -> list[str | None]:
    """`lines` with fenced and quoted ones replaced by None."""
    visible: list[str | None] = []
    fence = ""
    for line in lines:
        found = _FENCE_RE.match(line)
        if fence:
            closes = (
                found is not None
                and found.group("fence").startswith(fence)
                and not line.strip().strip(fence[0])
            )
            fence = "" if closes else fence
            visible.append(None)
        elif found is not None:
            fence = found.group("fence")
            visible.append(None)
        else:
            visible.append(None if line.lstrip().startswith(">") else line)
    if fence:
        raise ReportError("unclosed code fence")
    return visible


def parse_review_report(text: str) -> ReviewReport:
    """Parse one critic report, or raise :class:`ReportError`."""
    lines = text.strip().splitlines()
    if not lines:
        raise ReportError("empty report")
    panels_line = _PANELS_RE.match(lines[0].strip())
    if panels_line is None:
        raise ReportError("the first line must be `Panels active: <Name>[, <Name>...]`")
    panels = tuple(n.strip() for n in panels_line.group("names").split(",") if n.strip())
    visible = _unfenced(lines)
    last = visible[-1]
    counts = None if last is None else _COUNTS_RE.match(last.rstrip())
    if counts is None:
        raise ReportError("the last line must be `Findings: BLOCKER=n MAJOR=n MINOR=n OBS=n`")

    blocks: list[dict] = []
    current: dict | None = None
    marks: dict[str, list[str]] = {"Still": [], "Resolved": []}
    for number, line in enumerate(visible[1:-1], 2):
        if line is None:
            if current is not None:
                current["body"].append(lines[number - 1])
            continue
        line = line.rstrip()
        header = _STRICT_HEADER_RE.match(line)
        if header is not None:
            current = {"sev": header.group("sev"), "header": line, "body": [], "recurs": []}
            blocks.append(current)
            continue
        if _HEADERISH_RE.match(line):
            raise ReportError(f"line {number}: malformed finding header")
        if _COUNTS_RE.match(line):
            raise ReportError(f"line {number}: a second count line")
        mark = _MARK_RE.match(line)
        if mark is None:
            if _MARKISH_RE.match(line):
                raise ReportError(f"line {number}: malformed mark; write `Still: F3`")
            if current is not None:
                current["body"].append(line)
        elif mark.group("kind") == "Recurs":
            if current is None:
                raise ReportError(f"line {number}: `Recurs:` belongs inside a finding block")
            current["recurs"].append(mark.group("id"))
        else:
            marks[mark.group("kind")].append(mark.group("id"))

    findings = []
    for block in blocks:
        if block["recurs"] and block["sev"] not in ("BLOCKER", "MAJOR"):
            raise ReportError("`Recurs:` belongs in a BLOCKER or MAJOR block")
        segments = [s.strip() for s in block["header"].split("·")][1:]
        label = " · ".join(s for s in segments if not s.startswith("`"))
        findings.append(ReportFinding(
            block["sev"], block["header"], label,
            "\n".join(block["body"]).strip(), tuple(block["recurs"]),
        ))
    found = [sum(f.severity == sev for f in findings) for sev in _SEVERITY_ORDER]
    stated = [int(n) for n in counts.groups()]
    if found != stated:
        raise ReportError(f"the count line says {stated}, the report holds {found}")
    return ReviewReport(panels, tuple(findings), tuple(marks["Still"]), tuple(marks["Resolved"]))
