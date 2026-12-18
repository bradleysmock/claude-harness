"""Grade a requirements-findings report (exit 0 pass, 1 fail)."""
import re
import sys
from pathlib import Path

TICKET = '0001-session-timeout'
EXPECTED = 'consistency'          # dimension name, or None for "no findings"
MUST_CITE = [1, 2]        # requirement numbers a finding must reference
MAX_DIMENSIONS = 2


def fail(msg):
    print("FAIL:", msg)
    sys.exit(1)


work = Path(sys.argv[1])
report = work / ".tickets" / TICKET / "requirements-findings.md"
if not report.is_file():
    fail("no requirements-findings.md")
text = report.read_text(encoding="utf-8", errors="replace")
stanzas = re.split(r"(?m)^FINDING\s+\d+", text)[1:]
dims = {m.lower() for m in re.findall(r"(?mi)^-\s*Dimension:\s*([A-Za-z]+)", text)}

if EXPECTED is None:
    if stanzas or dims:
        fail(f"reported findings on a sound ticket: {sorted(dims)}")
    if "no findings" not in text.lower():
        fail("missing the no-findings summary")
    print("PASS")
    sys.exit(0)

if EXPECTED not in dims:
    fail(f"{EXPECTED} not among reported dimensions {sorted(dims)}")
if len(dims) > MAX_DIMENSIONS:
    fail(f"too many dimensions flagged: {sorted(dims)}")
if MUST_CITE:
    hit = [
        s for s in stanzas
        if re.search(rf"(?i)dimension:\s*{EXPECTED}", s)
        and all(re.search(rf"(?i)(FR|requirement)[\s#-]*{n}\b", s) for n in MUST_CITE)
    ]
    if not hit:
        fail(f"no {EXPECTED} finding cites requirements {MUST_CITE}")
print("PASS")
