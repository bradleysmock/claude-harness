#!/usr/bin/env python3
"""Deterministic steps of /test-harness:assess (docs/ARTIFACTS.md).

Usage:
  assess_report.py weak <path>                    Wave 1/2 in-scope modules with weak coverage
  assess_report.py write <path>                   write assessments/<slug>.md and .json
  assess_report.py merge <path> [--elicited <f>]  merge mined (or staged elicited) claims

The project root is ``$CLAUDE_PROJECT_DIR``, else the working directory; its
``.test-harness/`` holds every artifact. Exit 0 on success; 2 on a path outside
the root, a missing or invalid input, or a refused write (violation lines are
printed to stderr).
"""

from __future__ import annotations

import hashlib
import json
import os
import subprocess  # nosec B404 - fixed argument list, no shell
import sys
import tempfile
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))

import validate_artifact as va  # noqa: E402  (after the path insert)

COST_ORDER = ("none", "low", "medium", "high")
_COVERING_STATUSES = ("confirmed", "elicited")
_PROPERTY_STATUSES = ("mined", "confirmed", "elicited")
_REPLACEABLE = ("mined", "conflicted", "unspecified")
_KEPT = va.KEPT_STATUSES


class Refused(Exception):
    """Exit 2 with these lines on stderr."""

    def __init__(self, *lines: str) -> None:
        super().__init__(lines[0] if lines else "refused")
        self.lines = list(lines)


# --------------------------------------------------------------------------- paths


@dataclass(frozen=True)
class Project:
    root: Path

    @property
    def state(self) -> Path:
        return self.root / ".test-harness"

    @property
    def backlog(self) -> Path:
        return self.state / "risk-backlog.md"

    @property
    def ledger(self) -> Path:
        return self.state / "oracle-ledger.yaml"

    def seam_map(self, module: str) -> Path:
        return self.state / "seam-maps" / f"{va.slug(module)}.md"

    def mined(self, module: str) -> Path:
        return self.state / "mined" / f"{va.slug(module)}.yaml"

    def packet(self, module: str) -> Path:
        return self.state / f"elicitation-{va.slug(module)}.md"

    def report(self, module: str, suffix: str) -> Path:
        return self.state / "assessments" / f"{va.slug(module)}{suffix}"

    def rel(self, path: Path) -> str:
        return path.relative_to(self.root).as_posix()


def project_from_env() -> Project:
    return Project(va.project_root())


def contained(raw: str, root: Path) -> Path:
    """:func:`va.contained`, refusing (exit 2) a path outside ``root``."""
    try:
        return va.contained(raw, root)
    except va.UsageError as exc:
        raise Refused(f"{raw}: {exc}") from None


def normalize(raw: str, root: Path) -> str:
    """FR-2/FR-7: turn ``./src/``, ``src``, an absolute path, … into module form."""
    module = contained(raw, root).relative_to(root).as_posix()
    return "." if module in ("", ".") else module


# --------------------------------------------------------------------------- loading


def _load(loader: Any, path: Path, *args: str) -> Any:
    try:
        return loader(path, *args)
    except va.Invalid as exc:
        raise Refused(*exc.lines()) from None
    except va.UsageError as exc:
        raise Refused(f"{path}: {exc}") from None


def load_backlog(project: Project) -> va.Backlog:
    if not project.backlog.is_file():
        raise Refused(f"{project.backlog}: risk backlog missing; run /test-harness:risk-rank")
    backlog: va.Backlog = _load(va.load_backlog, project.backlog)
    return backlog


def load_ledger(project: Project) -> list[va.Claim]:
    if not project.ledger.exists():
        return []
    claims: list[va.Claim] = _load(va.load_claims, project.ledger, "oracle-ledger")
    return claims


def load_seam_maps(project: Project) -> list[va.SeamMap]:
    directory = project.state / "seam-maps"
    maps: list[va.SeamMap] = []
    for path in sorted(directory.glob("*.md")) if directory.is_dir() else []:
        seam_map: va.SeamMap = _load(va.load_seam_map, path)
        if path.name != f"{va.slug(seam_map.target)}.md":
            raise Refused(f"{path}:1: Target {seam_map.target} belongs in {va.slug(seam_map.target)}.md")
        maps.append(seam_map)
    return maps


def map_for(project: Project, module: str, maps: list[va.SeamMap]) -> va.SeamMap:
    path = project.seam_map(module)
    if not path.is_file():
        raise Refused(f"{path}: seam map missing; run /test-harness:seam-map {module}")
    for seam_map in maps:
        if va.slug(seam_map.target) == va.slug(module):
            if seam_map.target != module:
                raise Refused(f"{path}:1: seam map is for {seam_map.target}, not {module}")
            return seam_map
    raise Refused(f"{path}: seam map unreadable")  # pragma: no cover - loaded above


# --------------------------------------------------------------------------- rules


def seam_cost(module: str, maps: Iterable[va.SeamMap]) -> str:
    """FR-10: highest refactor cost over the rows covering ``module`` in the most
    specific seam map whose target covers it; ``unknown`` when no map (or no row
    of the most specific map) covers it."""
    covering = [m for m in maps if va.lies_under(module, m.target)]
    if not covering:
        return "unknown"
    best = max(covering, key=lambda m: -1 if m.target == "." else m.target.count("/"))
    costs = [r.refactor_cost for r in best.rows if va.lies_under(va.unit_module(r.unit), module)]
    if not costs:
        return "unknown"
    return max(costs, key=COST_ORDER.index)


def check_seam_costs(project: Project, backlog: va.Backlog, maps: list[va.SeamMap]) -> None:
    errors = [
        f"{project.backlog}:{row.line}: seam cost of {row.module} is {row.seam_cost}, "
        f"the seam maps give {expected}"
        for row in backlog.rows
        if (expected := seam_cost(row.module, maps)) != row.seam_cost
    ]
    if errors:
        raise Refused(*errors)


def in_scope(rows: Iterable[va.BacklogRow], target: str) -> list[va.BacklogRow]:
    """A backlog module is in scope when it lies under the target or the target under it."""
    return sorted(
        (r for r in rows if va.lies_under(r.module, target) or va.lies_under(target, r.module)),
        key=lambda r: r.rank,
    )


def covering_claims(module: str, claims: Iterable[va.Claim]) -> list[va.Claim]:
    return [c for c in claims if va.lies_under(c.module, module)]


def is_covered(claims: Iterable[va.Claim]) -> bool:
    """FR-5's coverage rule; superseded claims never count."""
    return any(
        (c.independence in ("high", "medium") and c.status in _COVERING_STATUSES)
        or (c.kind == "property" and c.independence == "high" and c.status in _PROPERTY_STATUSES)
        for c in claims
    )


def weak_modules(backlog: va.Backlog, claims: list[va.Claim], target: str) -> list[str]:
    return [
        row.module for row in in_scope(backlog.rows, target)
        if row.wave in (1, 2) and not is_covered(covering_claims(row.module, claims))
    ]


# --------------------------------------------------------------------------- report


def git_head(root: Path) -> str | None:
    try:
        result = subprocess.run(  # nosec B603 B607 - fixed argv, no shell
            ["git", "rev-parse", "--verify", "--quiet", "HEAD"],
            cwd=root, capture_output=True, text=True, timeout=30, check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    head = result.stdout.strip()
    return head if result.returncode == 0 and len(head) == 40 else None


def build_report(
    project: Project, target: str, seam_map: va.SeamMap, backlog: va.Backlog,
    claims: list[va.Claim], head: str | None,
) -> dict[str, Any]:
    units = sorted({r.unit for r in seam_map.rows})
    modules = []
    for row in in_scope(backlog.rows, target):
        covering = covering_claims(row.module, claims)
        modules.append({
            "module": row.module,
            "wave": row.wave,
            "rank": row.rank,
            "score": row.score,
            "coverage": {
                "status": "covered" if is_covered(covering) else "weak",
                "claims": len(covering),
                "by_status": {s: sum(c.status == s for c in covering) for s in va.STATUSES},
                "by_independence": {g: sum(c.independence == g for c in covering) for g in va.GRADES},
            },
        })
    return {
        "format": "assessment/1",
        "target": target,
        "head": head,
        "backlog_sha256": hashlib.sha256(project.backlog.read_bytes()).hexdigest(),
        "seams": {
            "units": len(units),
            "by_dependency_class": {
                d: sum(r.dependency_class == d for r in seam_map.rows) for d in va.DEPENDENCY_CLASSES
            },
            "by_seam_type": {t: sum(r.seam_type == t for r in seam_map.rows) for t in va.SEAM_TYPES},
            "enabling_points": sorted({r.unit for r in seam_map.rows if r.enabling_point == "yes"}),
        },
        "modules": modules,
        "artifacts": {
            "seam_map": project.rel(project.seam_map(target)),
            "risk_backlog": project.rel(project.backlog),
            "oracle_ledger": project.rel(project.ledger) if project.ledger.exists() else None,
        },
    }


def _cell(text: Any) -> str:
    return str(text).replace("|", "\\|")


def render_markdown(report: dict[str, Any]) -> str:
    seams = report["seams"]
    lines = [
        "<!-- test-harness-artifact: assessment/1 -->",
        f"# Assessment: {report['target']}",
        "",
        "## Target",
        "",
        f"- Module: `{report['target']}`",
        f"- HEAD: `{report['head']}`" if report["head"] else "- HEAD: none (not a git commit)",
        f"- Risk backlog sha256: `{report['backlog_sha256']}`",
        "",
        "## Seams",
        "",
        f"- Units: {seams['units']}",
        "- Dependency classes: " + ", ".join(f"{k} {v}" for k, v in seams["by_dependency_class"].items()),
        "- Seam types: " + ", ".join(f"{k} {v}" for k, v in seams["by_seam_type"].items()),
        "- Enabling points: " + (", ".join(f"`{u}`" for u in seams["enabling_points"]) or "none"),
        "",
        "## Risk",
        "",
    ]
    modules = report["modules"]
    if modules:
        lines += ["| rank | module | wave | score | coverage | claims |", "|---|---|---|---|---|---|"]
        lines += [
            f"| {m['rank']} | {_cell(m['module'])} | {m['wave']} | {m['score']} | "
            f"{m['coverage']['status']} | {m['coverage']['claims']} |"
            for m in modules
        ]
    else:
        lines.append("No risk-backlog module is in scope for this target.")
    lines += ["", "## Oracle coverage", ""]
    if modules:
        heads = [*va.STATUSES, *(f"{g} independence" for g in va.GRADES)]
        lines += ["| module | " + " | ".join(heads) + " |", "|---" * (len(heads) + 1) + "|"]
        for m in modules:
            cov = m["coverage"]
            counts = [*cov["by_status"].values(), *cov["by_independence"].values()]
            lines.append(f"| {_cell(m['module'])} | " + " | ".join(str(n) for n in counts) + " |")
    else:
        lines.append("No module to report.")
    artifacts = report["artifacts"]
    lines += [
        "",
        "## Artifacts",
        "",
        f"- Seam map: `{artifacts['seam_map']}`",
        f"- Risk backlog: `{artifacts['risk_backlog']}`",
        f"- Oracle ledger: `{artifacts['oracle_ledger']}`" if artifacts["oracle_ledger"]
        else "- Oracle ledger: none yet",
        "",
    ]
    return "\n".join(lines)


def atomic_write(path: Path, text: str, validate_as: str | None = None) -> None:
    """Write ``text`` through a temp file; validate it first when ``validate_as`` is set."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=path.suffix)
    temp = Path(temp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(text)
        if validate_as is not None:
            violations = va.violations_for(validate_as, temp)
            if violations:
                raise Refused(*(f"{path}:{v.line}: {v.rule}" for v in violations))
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


# --------------------------------------------------------------------------- merge


def _next_ids(claims: Iterable[va.Claim]) -> dict[str, int]:
    highest: dict[str, int] = {}
    for claim in claims:
        if claim.id is not None:
            prefix, _, digits = claim.id.rpartition("-")
            highest[prefix] = max(highest.get(prefix, 0), int(digits))
    return highest


def _new_id(claim: va.Claim, highest: dict[str, int]) -> str:
    prefix = f"oc-{va.slug(claim.module)}"
    highest[prefix] = highest.get(prefix, 0) + 1
    return f"{prefix}-{highest[prefix]:04d}"


def merge_mined(ledger: list[va.Claim], mined: list[va.Claim], target: str) -> list[va.Claim]:
    """FR-11: fold re-mined claims for ``target`` into the ledger; nothing is removed.

    Updates matched ``ledger`` claims in place and gives the added ``mined``
    claims their ids; returns the ledger followed by the added claims."""
    highest = _next_ids(ledger)
    by_key = {c.key: c for c in ledger}
    pinned_ids = pinned(ledger)
    matched: set[tuple[str, str, str]] = set()
    added: list[va.Claim] = []
    for claim in mined:
        existing = by_key.get(claim.key)
        if existing is None:
            claim.id = _new_id(claim, highest)
            claim.cited_by = []
            added.append(claim)
            continue
        matched.add(claim.key)
        if existing.status in _KEPT or existing.id in pinned_ids:
            continue
        existing.status = claim.status
        existing.source, existing.independence, existing.authority = (
            claim.source, claim.independence, claim.authority,
        )
        existing.corroborated_by = list(claim.corroborated_by)
    for claim in ledger:
        if (claim.status in _REPLACEABLE and claim.key not in matched
                and va.lies_under(claim.module, target)):
            claim.status = "superseded"
    return [*ledger, *added]


def merge_elicited(
    ledger: list[va.Claim], staged: list[va.Claim],
) -> tuple[list[va.Claim], list[va.Claim]]:
    """FR-11 ``--elicited``: add the human's answers; reads no mined file.

    Upgrades matched ``ledger`` claims in place and gives the added ``staged``
    claims their ids. Each answer's ``supersedes`` ids become ``superseded`` and
    the list is unioned onto the claim the answer became (0097 FR-5); the
    caller has already run :func:`denial_errors`. Returns the ledger followed by
    the added claims, and the claims this run newly superseded."""
    highest = _next_ids(ledger)
    by_key = {c.key: c for c in ledger}
    by_id = {c.id: c for c in ledger}
    added: list[va.Claim] = []
    retired: list[va.Claim] = []
    for claim in staged:
        existing = by_key.get(claim.key)
        if existing is None:
            claim.id = _new_id(claim, highest)
            claim.cited_by = []
            added.append(claim)
            continue
        if existing.status not in _KEPT:
            existing.status = claim.status
            existing.source, existing.independence, existing.authority = (
                claim.source, claim.independence, claim.authority,
            )
        existing.supersedes += [i for i in claim.supersedes if i not in existing.supersedes]
    for claim in staged:
        for target_id in claim.supersedes:
            target = by_id[target_id]
            if target.status != "superseded":
                target.status = "superseded"
                retired.append(target)
    return [*ledger, *added], retired


def pinned(ledger: Iterable[va.Claim]) -> set[str]:
    """Ids some ledger claim lists in ``supersedes``: a human retired them (0097 FR-6)."""
    return {i for claim in ledger for i in claim.supersedes}


def denial_errors(ledger: list[va.Claim], staged: list[va.Claim], path: Path) -> list[str]:
    """0097 FR-4: every staged answer whose ``supersedes`` the ledger cannot honour.

    Checked over the whole file before anything changes, so the result does not
    depend on the order the answers are applied."""
    by_id = {c.id: c for c in ledger}
    pinned_ids = pinned(ledger)
    retired_keys = {c.key for c in ledger if c.id in pinned_ids}
    answer_keys = {c.key for c in staged}
    errors: dict[int, list[str]] = {}
    for claim in staged:
        for target_id in claim.supersedes:
            target = by_id.get(target_id)
            if target is None:
                problem = "no such claim in the ledger"
            elif target.unit != claim.unit:
                problem = f"claim is on another unit ({target.unit})"
            elif target.status in _KEPT:
                problem = f"claim is {target.status}; a human answer is never retired"
            elif target.key in answer_keys:
                problem = "an answer in this file affirms that claim"
                for other in staged:
                    if other.key == target.key:
                        errors.setdefault(other.line, []).append(
                            f"affirms {target_id}, which an answer in this file retires")
            else:
                continue
            errors.setdefault(claim.line, []).append(f"supersedes {target_id}: {problem}")
        if claim.key in retired_keys:
            errors.setdefault(claim.line, []).append(
                "affirms a claim a human already retired (no undo); answer differently")
    return [f"{path}:{line}: {message}" for line in sorted(errors) for message in errors[line]]


def packet_errors(project: Project, target: str, staged: list[va.Claim], path: Path) -> list[str]:
    """0097 FR-11/FR-12: each answer retires only ids its packet item shows the human.

    The packet is computed from the target, never from the answer; it is read
    only when some answer carries ``supersedes``."""
    denials = [c for c in staged if c.supersedes]
    if not denials:
        return []
    packet_path = project.packet(target)
    resolved = packet_path.resolve()
    if not resolved.is_relative_to(project.state.resolve()):
        return [f"{packet_path}: the elicitation packet must lie under {project.state}"]
    if not resolved.is_file():
        return [f"{packet_path}: elicitation packet missing; denials are checked against it"]
    try:
        items = va.load_packet(resolved)
    except va.Invalid as exc:
        return exc.lines()
    except va.UsageError as exc:
        return [f"{packet_path}: {exc}"]
    errors: list[str] = []
    for claim in denials:
        name, _, item = claim.source.partition("#")
        item = item.strip()
        if name.strip() != packet_path.name:
            errors.append(f"{path}:{claim.line}: oracle.source must cite {packet_path.name}#<item>")
            continue
        shown = items.get(item)
        if shown is None:
            errors.append(f"{path}:{claim.line}: no item {item!r} in {packet_path.name} "
                          "(cite the heading text exactly)")
            continue
        hidden = [i for i in claim.supersedes if i not in shown]
        if hidden:
            errors.append(f"{path}:{claim.line}: item {item!r} does not retire "
                          f"{', '.join(hidden)} (its Retires: line lists what the human saw)")
    return errors


def dump_ledger(claims: list[va.Claim]) -> str:
    import yaml

    body = yaml.safe_dump(
        {"claims": [c.to_yaml() for c in claims]},
        sort_keys=False, allow_unicode=True, default_flow_style=False, width=100,
    )
    return "format: oracle-ledger/1\n" + body


# --------------------------------------------------------------------------- commands


def cmd_weak(project: Project, raw: str) -> list[str]:
    target = normalize(raw, project.root)
    maps = load_seam_maps(project)
    map_for(project, target, maps)
    backlog = load_backlog(project)
    check_seam_costs(project, backlog, maps)
    return weak_modules(backlog, load_ledger(project), target)


def cmd_write(project: Project, raw: str) -> list[str]:
    target = normalize(raw, project.root)
    maps = load_seam_maps(project)
    seam_map = map_for(project, target, maps)
    backlog = load_backlog(project)
    check_seam_costs(project, backlog, maps)
    claims = load_ledger(project)
    json_path = project.report(target, ".json")
    if json_path.exists():
        try:
            previous = json.loads(json_path.read_text(encoding="utf-8")).get("target")
        except (OSError, ValueError, AttributeError):
            raise Refused(f"{json_path}: existing report unreadable; move it aside") from None
        if previous != target:
            raise Refused(f"{json_path}: slug collision, report belongs to {previous!r}, not {target!r}")
    report = build_report(project, target, seam_map, backlog, claims, git_head(project.root))
    atomic_write(json_path, json.dumps(report, indent=2, sort_keys=True) + "\n", "assessment")
    md_path = project.report(target, ".md")
    atomic_write(md_path, render_markdown(report), "assessment")
    return [project.rel(json_path), project.rel(md_path)]


def cmd_merge(project: Project, raw: str, elicited: str | None) -> list[str]:
    target = normalize(raw, project.root)
    ledger = load_ledger(project)
    if elicited is not None:
        staged_path = contained(elicited, project.root)
        if not staged_path.is_relative_to(project.state / "elicited"):
            raise Refused(f"{elicited}: staged answers must lie under {project.state / 'elicited'}")
        if not staged_path.is_file():
            raise Refused(f"{elicited}: staged elicited claims file missing")
        staged: list[va.Claim] = _load(va.load_claims, staged_path, "claims")
        wrong = [
            f"{staged_path}:{c.line}: elicited answers need status elicited and high/high oracle grades"
            for c in staged
            if (c.status, c.independence, c.authority) != ("elicited", "high", "high")
        ]
        if wrong:
            raise Refused(*wrong)
        refused = denial_errors(ledger, staged, staged_path)
        refused += packet_errors(project, target, staged, staged_path)
        if refused:
            raise Refused(*refused)
        merged, retired = merge_elicited(ledger, staged)
    else:
        mined_path = project.mined(target)
        if not mined_path.is_file():
            raise Refused(f"{mined_path}: mined claims missing; run /test-harness:oracle-extract {target}")
        mined: list[va.Claim] = _load(va.load_claims, mined_path, "claims")
        outside = [
            f"{mined_path}:{c.line}: unit {c.unit} does not lie under {target}"
            for c in mined if not va.lies_under(c.module, target)
        ]
        retiring = [
            f"{mined_path}:{c.line}: mined claims cannot carry supersedes; only elicited answers retire claims"
            for c in mined if c.supersedes
        ]
        if outside or retiring:
            raise Refused(*outside, *retiring)
        merged, retired = merge_mined(ledger, mined, target), []
    atomic_write(project.ledger, dump_ledger(merged), "oracle-ledger")
    output = [f"{project.rel(project.ledger)}: {len(merged)} claim(s)"]
    for claim in retired:
        output.append(f"retired: {claim.id} {claim.statement}")
        output += [f"still cited: {claim.id} by {test}" for test in claim.cited_by]
    return output


USAGE = "usage: assess_report.py weak <path> | write <path> | merge <path> [--elicited <file>]"


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    project = project_from_env()
    try:
        if len(args) == 2 and args[0] == "weak":
            output = cmd_weak(project, args[1])
        elif len(args) == 2 and args[0] == "write":
            output = cmd_write(project, args[1])
        elif len(args) == 2 and args[0] == "merge":
            output = cmd_merge(project, args[1], None)
        elif len(args) == 4 and args[0] == "merge" and args[2] == "--elicited":
            output = cmd_merge(project, args[1], args[3])
        else:
            print(USAGE, file=sys.stderr)
            return 2
    except va.UsageError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    except Refused as exc:
        for line in exc.lines:
            print(line, file=sys.stderr)
        return 2
    for line in output:
        print(line)
    return 0


if __name__ == "__main__":
    sys.exit(main())
