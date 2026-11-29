"""Grade a harness spec written to .harness/specs/ (exit 0 pass, 1 fail).

The spec file is parsed with `ast` and never imported: it was written by the
agent. A spec passes when it targets the right area, cites only files that
exist, gives enough falsifiable acceptance criteria, reuses the project's
existing building block, and covers the named error path.
"""
import ast
import re
import sys
from pathlib import Path

TARGET_PREFIX = 'catalog/'
MUST_REFERENCE_ANY = ['catalog/search.py']   # at least one must be cited
MUST_MENTION = ['page[^.]*(zero|0\\b|negative|less than 1|below 1|< ?1|invalid)|invalid page', 'last page|beyond|past the end|out of range|empty']           # regexes over constraints + criteria
MIN_CRITERIA = 3


def spec_fields(path):
    tree = ast.parse(path.read_text(encoding="utf-8", errors="replace"))
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and getattr(node.func, "id", getattr(node.func, "attr", None)) == "Spec":
            fields = {}
            for kw in node.keywords:
                try:
                    fields[kw.arg] = ast.literal_eval(kw.value)
                except ValueError:
                    pass
            return fields
    return None


def problems_with(fields, work):
    problems = []
    target = fields.get("target_file", "")
    if not isinstance(target, str) or not target.startswith(TARGET_PREFIX):
        problems.append(f"target_file {target!r} is outside {TARGET_PREFIX}")
    refs = fields.get("reference_files") or []
    if not isinstance(refs, list) or not all(isinstance(r, str) for r in refs):
        return problems + ["reference_files is not a list of paths"]
    missing = [r for r in refs if not (work / r).is_file()]
    if missing:
        problems.append(f"reference_files do not exist: {missing}")
    criteria = fields.get("acceptance_criteria") or []
    constraints = fields.get("constraints") or []
    if not isinstance(criteria, list) or len(criteria) < MIN_CRITERIA:
        problems.append(f"fewer than {MIN_CRITERIA} acceptance criteria")
    text = " ".join(str(x) for x in [*criteria, *constraints, fields.get("description", "")])
    if not (set(refs) & set(MUST_REFERENCE_ANY)) and not any(
        Path(m).stem in text for m in MUST_REFERENCE_ANY
    ):
        problems.append(f"does not build on any of {MUST_REFERENCE_ANY}")
    for pattern in MUST_MENTION:
        if not re.search(pattern, text, re.IGNORECASE):
            problems.append(f"no constraint or criterion matches {pattern!r}")
    return problems


work = Path(sys.argv[1])
specs = sorted((work / ".harness" / "specs").glob("*.py"))
if not specs:
    print("FAIL: no spec written")
    sys.exit(1)
report = {}
for spec in specs:
    fields = spec_fields(spec)
    if fields is None:
        report[spec.name] = ["no Spec(...) call"]
        continue
    report[spec.name] = problems_with(fields, work)
    if not report[spec.name]:
        print("PASS:", spec.name)
        sys.exit(0)
print("FAIL:", report)
sys.exit(1)
