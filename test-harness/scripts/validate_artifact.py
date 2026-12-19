#!/usr/bin/env python3
"""Validate a test-harness artifact against its v1 format (docs/ARTIFACTS.md).

Usage: validate_artifact.py <kind> <path>

Kinds: seam-map, risk-backlog, oracle-ledger, claims, frozen-net, assessment, packet.

Exit 0 when the file conforms; 1 with one ``<path>:<line>: <rule>`` line per
violation; 2 on a usage error, a path resolving outside the project root
(``$CLAUDE_PROJECT_DIR``, else the working directory), an unreadable file, an
unknown format version or missing PyYAML. The ``load_*`` functions are the
readers ``assess_report.py`` imports, so both scripts parse every artifact the
same way.
"""

from __future__ import annotations

import json
import os
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, NamedTuple

KINDS = (
    "seam-map", "risk-backlog", "oracle-ledger", "claims", "frozen-net", "assessment", "packet",
)

DEPENDENCY_CLASSES = ("PURE", "IO", "HIDDEN")
SEAM_TYPES = ("INJECTABLE", "MODULE-MOCKABLE", "REQUIRES-REFACTOR", "-")
REFACTOR_COSTS = ("none", "low", "medium", "high")
SEAM_COSTS = (*REFACTOR_COSTS, "unknown")
CLAIM_KINDS = ("precondition", "postcondition", "invariant", "example", "property", "error")
GRADES = ("high", "medium", "low")
STATUSES = ("mined", "conflicted", "elicited", "confirmed", "unspecified", "superseded")
# The statuses a human set; only they may carry ``supersedes`` in the ledger.
KEPT_STATUSES = ("elicited", "confirmed")

SEAM_HEADER = (
    "unit", "collaborator", "dependency class", "seam type",
    "substitution", "refactor cost", "enabling point",
)
BACKLOG_HEADER = (
    "rank", "module", "score", "churn", "blast radius",
    "complexity", "defect signal", "seam cost",
)
# Wave 1 is high risk with a low seam cost; Wave 2 high risk with a high one,
# where an unknown cost ranks as high (ARTIFACTS.md, risk-backlog/1).
LOW_SEAM_COSTS = ("none", "low")
HIGH_SEAM_COSTS = ("medium", "high", "unknown")

_MD_MARKER = re.compile(r"^<!-- test-harness-artifact: ([a-z-]+)/(\d+) -->$")
_FORMAT = re.compile(r"^([a-z-]+)/(\d+)$")
_NET_FORMAT = re.compile(r"^# format: (\S+)$")
_NET_ENTRY = re.compile(r"^(/[^\t]+)\t([0-9a-f]{64})$")
_SEPARATOR_CELL = re.compile(r"^:?-{3,}:?$")
_PIPE = re.compile(r"(?<!\\)\|")
_INT = re.compile(r"^\d+$")
_NUMBER = re.compile(r"^\d+(?:\.\d+)?$")
_CLAIM_ID = re.compile(r"^oc-(.+)-(\d{4,})$")
_HEX40 = re.compile(r"^[0-9a-f]{40}$")
_HEX64 = re.compile(r"^[0-9a-f]{64}$")


class Violation(NamedTuple):
    line: int
    rule: str


class UsageError(Exception):
    """Exit 2: the file cannot be judged (unreadable, unknown version, no PyYAML)."""


class Invalid(Exception):
    """The file was read but breaks its format."""

    def __init__(self, path: Path, violations: list[Violation]) -> None:
        super().__init__(f"{path}: {len(violations)} violation(s)")
        self.path = path
        self.violations = violations

    def lines(self) -> list[str]:
        return [f"{self.path}:{v.line}: {v.rule}" for v in self.violations]


# --------------------------------------------------------------------------- paths


def is_module(text: str) -> bool:
    """FR-2 module form: root-relative, ``/``-separated, no ``./``, no trailing ``/``."""
    if text == ".":
        return True
    if not text or text.startswith("/") or text.endswith("/") or "::" in text:
        return False
    return all(part not in ("", ".", "..") for part in text.split("/"))


def split_unit(text: str) -> tuple[str, str] | None:
    """``<module>::<symbol>`` → (module, symbol), or None when malformed."""
    module, sep, symbol = text.partition("::")
    if not sep or not symbol or not is_module(module):
        return None
    return module, symbol


def unit_module(unit: str) -> str:
    """The module part of a unit (the whole text when it is not a well-formed unit)."""
    parts = split_unit(unit)
    return parts[0] if parts else unit


def lies_under(path: str, module: str) -> bool:
    """X lies under M when X equals M or starts with ``M/``; everything lies under ``.``."""
    return module == "." or path == module or path.startswith(module + "/")


def slug(module: str) -> str:
    return "_root" if module == "." else module.replace("/", "__")


# --------------------------------------------------------------------------- shared


def _read(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise UsageError(f"cannot read: {exc.__class__.__name__}") from exc


def _md_marker(lines: list[str], kind: str, out: list[Violation]) -> bool:
    """Check line 1 is ``kind``'s v1 marker. False when the rest cannot be trusted."""
    match = _MD_MARKER.match(lines[0]) if lines else None
    if match is None:
        out.append(Violation(1, f"first line must be <!-- test-harness-artifact: {kind}/1 -->"))
        return False
    if match.group(1) != kind:
        out.append(Violation(1, f"marker names kind {match.group(1)!r}, expected {kind!r}"))
        return False
    if match.group(2) != "1":
        raise UsageError(f"unknown {kind} format version {match.group(2)}")
    return True


def _cells(line: str) -> list[str] | None:
    stripped = line.strip()
    if not (stripped.startswith("|") and stripped.endswith("|")) or len(stripped) < 2:
        return None
    return [c.strip().replace("\\|", "|") for c in _PIPE.split(stripped)[1:-1]]


@dataclass
class _Table:
    header_line: int
    header: list[str]
    rows: list[tuple[int, list[str]]] = field(default_factory=list)


def _read_table(lines: list[str], start: int, out: list[Violation]) -> tuple[_Table | None, int]:
    """Read the table whose header is ``lines[start]`` (0-based). Returns (table, next index)."""
    header = _cells(lines[start]) or []
    table = _Table(start + 1, header)
    i = start + 1
    if i >= len(lines) or not (sep := _cells(lines[i])) or not all(
        _SEPARATOR_CELL.match(c) for c in sep
    ):
        out.append(Violation(start + 2, "table header must be followed by a |---| separator row"))
        return None, i
    i += 1
    while i < len(lines) and lines[i].strip().startswith("|"):
        cells = _cells(lines[i])
        if cells is None:
            out.append(Violation(i + 1, "table row must start and end with |"))
        else:
            table.rows.append((i + 1, cells))
        i += 1
    return table, i


def number(text: str) -> int | float | None:
    if _INT.match(text):
        return int(text)
    if _NUMBER.match(text):
        return float(text)
    return None


# --------------------------------------------------------------------------- seam-map


@dataclass(frozen=True)
class SeamRow:
    line: int
    unit: str
    collaborator: str
    dependency_class: str
    seam_type: str
    substitution: str
    refactor_cost: str
    enabling_point: str


@dataclass
class SeamMap:
    target: str
    rows: list[SeamRow]


_COST_FOR_SEAM = {
    "INJECTABLE": ("none",),
    "MODULE-MOCKABLE": ("low",),
    "REQUIRES-REFACTOR": ("medium", "high"),
    "-": ("none",),
}


def parse_seam_map(text: str) -> tuple[SeamMap | None, list[Violation]]:
    out: list[Violation] = []
    lines = text.splitlines()
    if not _md_marker(lines, "seam-map", out):
        return None, out
    i = 1
    while i < len(lines) and not lines[i].strip():
        i += 1
    target = ""
    if i < len(lines) and lines[i].startswith("Target: "):
        target = lines[i][len("Target: "):].strip()
        if not is_module(target):
            out.append(Violation(i + 1, f"Target {target!r} is not a root-relative module path"))
            target = ""
    else:
        out.append(Violation(i + 1 if i < len(lines) else 1, "Target: <module> must follow the marker"))
    tables: list[_Table] = []
    j = i + 1
    while j < len(lines):
        if lines[j].strip().startswith("|"):
            table, j = _read_table(lines, j, out)
            if table is not None:
                tables.append(table)
            continue
        j += 1
    if len(tables) != 1:
        out.append(Violation(1, f"expected exactly one table, found {len(tables)}"))
    rows: list[SeamRow] = []
    if tables:
        rows = _seam_rows(tables[0], target, out)
    return (SeamMap(target, rows) if not out else None), out


def _seam_rows(table: _Table, target: str, out: list[Violation]) -> list[SeamRow]:
    if tuple(table.header) != SEAM_HEADER:
        out.append(Violation(table.header_line, "header must be | " + " | ".join(SEAM_HEADER) + " |"))
        return []
    rows: list[SeamRow] = []
    seen: set[tuple[str, str]] = set()
    for line, cells in table.rows:
        if len(cells) != len(SEAM_HEADER):
            out.append(Violation(line, f"expected {len(SEAM_HEADER)} cells, found {len(cells)}"))
            continue
        row = SeamRow(line, *cells)
        unit = split_unit(row.unit)
        if unit is None:
            out.append(Violation(line, f"unit {row.unit!r} is not <module>::<symbol>"))
        elif target and not lies_under(unit[0], target):
            out.append(Violation(line, f"unit {row.unit!r} does not lie under target {target!r}"))
        if not row.collaborator:
            out.append(Violation(line, "collaborator is empty (write - for none)"))
        if not row.substitution:
            out.append(Violation(line, "substitution is empty (write - for none)"))
        for value, allowed, name in (
            (row.dependency_class, DEPENDENCY_CLASSES, "dependency class"),
            (row.seam_type, SEAM_TYPES, "seam type"),
            (row.refactor_cost, REFACTOR_COSTS, "refactor cost"),
            (row.enabling_point, ("yes", "no"), "enabling point"),
        ):
            if value not in allowed:
                out.append(Violation(line, f"{name} {value!r} not in {'|'.join(allowed)}"))
        if (row.dependency_class == "PURE") != (row.seam_type == "-"):
            out.append(Violation(line, "PURE pairs with seam type -, and only PURE does"))
        allowed_costs = _COST_FOR_SEAM.get(row.seam_type)
        if allowed_costs and row.refactor_cost not in allowed_costs:
            out.append(Violation(
                line, f"seam type {row.seam_type} requires refactor cost {'|'.join(allowed_costs)}"
            ))
        if row.collaborator == "-" and row.dependency_class != "PURE":
            out.append(Violation(line, "a row with collaborator - must be PURE"))
        key = (row.unit, row.collaborator)
        if key in seen:
            out.append(Violation(line, f"duplicate row for {row.unit} / {row.collaborator}"))
        seen.add(key)
        rows.append(row)
    for row in rows:
        if row.collaborator == "-" and sum(r.unit == row.unit for r in rows) > 1:
            out.append(Violation(row.line, f"{row.unit} has collaborator - and other rows"))
    return rows


# --------------------------------------------------------------------------- risk-backlog


@dataclass(frozen=True)
class BacklogRow:
    line: int
    wave: int
    rank: int
    module: str
    score: int | float
    seam_cost: str


@dataclass
class Backlog:
    rows: list[BacklogRow]


def parse_backlog(text: str) -> tuple[Backlog | None, list[Violation]]:
    out: list[Violation] = []
    lines = text.splitlines()
    if not _md_marker(lines, "risk-backlog", out):
        return None, out
    rows: list[BacklogRow] = []
    wave = 0
    tables_in_wave: dict[int, int] = {}
    i = 1
    while i < len(lines):
        text_line = lines[i].strip()
        heading = re.match(r"^## Wave (\d+)$", text_line)
        if heading:
            wave_number = int(heading.group(1))
            if wave_number != wave + 1 or wave_number > 3:
                out.append(Violation(i + 1, f"expected ## Wave {wave + 1}, found ## Wave {wave_number}"))
            wave = wave_number
            tables_in_wave[wave] = 0
        elif text_line.startswith("|"):
            table, i = _read_table(lines, i, out)
            if wave == 0:
                out.append(Violation(i, "table outside a ## Wave section"))
            elif table is not None:
                tables_in_wave[wave] = tables_in_wave.get(wave, 0) + 1
                rows.extend(_backlog_rows(table, wave, out))
            continue
        i += 1
    for w in (1, 2, 3):
        if tables_in_wave.get(w) != 1:
            out.append(Violation(1, f"## Wave {w} must hold exactly one table (header even when empty)"))
    _backlog_set_rules(rows, out)
    return (Backlog(rows) if not out else None), out


def _backlog_rows(table: _Table, wave: int, out: list[Violation]) -> list[BacklogRow]:
    if tuple(table.header) != BACKLOG_HEADER:
        out.append(Violation(table.header_line, "header must be | " + " | ".join(BACKLOG_HEADER) + " |"))
        return []
    rows: list[BacklogRow] = []
    for line, cells in table.rows:
        if len(cells) != len(BACKLOG_HEADER):
            out.append(Violation(line, f"expected {len(BACKLOG_HEADER)} cells, found {len(cells)}"))
            continue
        rank, module, score, *metrics, seam_cost = cells
        ok = True
        if not _INT.match(rank) or int(rank) < 1:
            out.append(Violation(line, f"rank {rank!r} is not a positive integer"))
            ok = False
        if not is_module(module):
            out.append(Violation(line, f"module {module!r} is not a root-relative module path"))
            ok = False
        for name, value in zip(BACKLOG_HEADER[2:7], (score, *metrics)):
            if number(value) is None:
                out.append(Violation(line, f"{name} {value!r} is not a non-negative number"))
                ok = False
        if seam_cost not in SEAM_COSTS:
            out.append(Violation(line, f"seam cost {seam_cost!r} not in {'|'.join(SEAM_COSTS)}"))
            ok = False
        elif wave == 1 and seam_cost not in LOW_SEAM_COSTS:
            out.append(Violation(line, f"Wave 1 needs seam cost none|low, found {seam_cost}"))
        elif wave == 2 and seam_cost not in HIGH_SEAM_COSTS:
            out.append(Violation(line, f"Wave 2 needs seam cost medium|high|unknown, found {seam_cost}"))
        parsed = number(score)
        if ok and parsed is not None:
            rows.append(BacklogRow(line, wave, int(rank), module, parsed, seam_cost))
    return rows


def _backlog_set_rules(rows: list[BacklogRow], out: list[Violation]) -> None:
    ranks: set[int] = set()
    modules: list[BacklogRow] = []
    for row in rows:
        if row.rank in ranks:
            out.append(Violation(row.line, f"duplicate rank {row.rank}"))
        ranks.add(row.rank)
        for other in modules:
            if row.module == other.module:
                out.append(Violation(row.line, f"duplicate module {row.module}"))
            elif lies_under(row.module, other.module) or lies_under(other.module, row.module):
                out.append(Violation(row.line, f"module {row.module} nests with {other.module}"))
        modules.append(row)
    if ranks and ranks != set(range(1, len(rows) + 1)):
        out.append(Violation(1, f"ranks must be exactly 1..{len(rows)}"))


# --------------------------------------------------------------------------- ledgers


@dataclass
class Claim:
    unit: str
    kind: str
    statement: str
    source: str
    independence: str
    authority: str
    status: str
    id: str | None = None
    corroborated_by: list[str] = field(default_factory=list)
    cited_by: list[str] = field(default_factory=list)
    supersedes: list[str] = field(default_factory=list)
    line: int = 0

    @property
    def module(self) -> str:
        return unit_module(self.unit)

    @property
    def key(self) -> tuple[str, str, str]:
        return (self.unit, self.kind, self.statement)

    def to_yaml(self) -> dict[str, Any]:
        data: dict[str, Any] = {}
        if self.id is not None:
            data["id"] = self.id
        data.update(
            unit=self.unit,
            kind=self.kind,
            statement=self.statement,
            oracle={
                "source": self.source,
                "independence": self.independence,
                "authority": self.authority,
            },
            corroborated_by=list(self.corroborated_by),
            status=self.status,
            cited_by=list(self.cited_by),
        )
        if self.supersedes:
            data["supersedes"] = list(self.supersedes)
        return data


_CLAIM_REQUIRED = ("unit", "kind", "statement", "oracle", "status")
_CLAIM_LISTS = ("corroborated_by", "cited_by")
_CLAIM_OPTIONAL = (*_CLAIM_LISTS, "supersedes")
_ORACLE_KEYS = ("source", "independence", "authority")


def _yaml() -> Any:
    try:
        import yaml
    except ImportError as exc:
        raise UsageError("PyYAML is required (pip install pyyaml)") from exc
    return yaml


def parse_claims(text: str, kind: str) -> tuple[list[Claim] | None, list[Violation]]:
    """Parse an ``oracle-ledger`` (ids required) or ``claims`` (ids forbidden) file."""
    yaml = _yaml()
    out: list[Violation] = []
    try:
        node = yaml.compose(text, Loader=yaml.SafeLoader)
        data = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        mark = getattr(exc, "problem_mark", None) or getattr(exc, "context_mark", None)
        line = mark.line + 1 if mark is not None else 1
        problem = getattr(exc, "problem", None) or exc.__class__.__name__
        return None, [Violation(line, f"YAML not loadable with safe_load: {problem}")]
    if not isinstance(data, dict) or node is None:
        return None, [Violation(1, "top level must be a mapping with format and claims")]
    lines = _key_lines(node)
    fmt = data.get("format")
    match = _FORMAT.match(fmt) if isinstance(fmt, str) else None
    if match is None or match.group(1) != kind:
        out.append(Violation(lines.get("format", 1), f"format must be {kind}/1"))
        return None, out
    if match.group(2) != "1":
        raise UsageError(f"unknown {kind} format version {match.group(2)}")
    for key in data:
        if key not in ("format", "claims"):
            out.append(Violation(lines.get(str(key), 1), f"unknown top-level key {key!r}"))
    items = data.get("claims")
    if not isinstance(items, list):
        out.append(Violation(lines.get("claims", 1), "claims must be a list (claims: [] when none)"))
        return None, out
    item_nodes = _claims_nodes(node)
    claims: list[Claim] = []
    for index, item in enumerate(items):
        item_node = item_nodes[index] if index < len(item_nodes) else None
        line = item_node.start_mark.line + 1 if item_node is not None else 1
        claim = _claim(item, line, kind, out)
        if claim is not None:
            claims.append(claim)
    _claim_set_rules(claims, kind, out)
    return (claims if not out else None), out


def _key_lines(node: Any) -> dict[str, int]:
    lines: dict[str, int] = {}
    for key_node, _ in getattr(node, "value", []) or []:
        if isinstance(getattr(key_node, "value", None), str):
            lines[key_node.value] = key_node.start_mark.line + 1
    return lines


def _claims_nodes(node: Any) -> list[Any]:
    for key_node, value_node in getattr(node, "value", []) or []:
        if getattr(key_node, "value", None) == "claims" and isinstance(value_node.value, list):
            return list(value_node.value)
    return []


def _nonempty_string(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _claim(item: Any, line: int, kind: str, out: list[Violation]) -> Claim | None:
    if not isinstance(item, dict):
        out.append(Violation(line, "each claim must be a mapping"))
        return None
    before = len(out)
    allowed = (*_CLAIM_REQUIRED, *_CLAIM_OPTIONAL, *(("id",) if kind == "oracle-ledger" else ()))
    for key in item:
        if key == "id" and kind == "claims":
            out.append(Violation(line, "staged claims carry no id; assess_report.py merge assigns ids"))
        elif key not in allowed:
            out.append(Violation(line, f"unknown claim key {key!r}"))
    for key in (*_CLAIM_REQUIRED, *(("id",) if kind == "oracle-ledger" else ())):
        if key not in item:
            out.append(Violation(line, f"claim is missing {key}"))
    if len(out) > before:
        return None
    for key in ("unit", "statement", *(("id",) if kind == "oracle-ledger" else ())):
        if not _nonempty_string(item[key]):
            out.append(Violation(line, f"{key} must be a non-empty string"))
    oracle = item["oracle"]
    if not isinstance(oracle, dict) or set(oracle) != set(_ORACLE_KEYS):
        out.append(Violation(line, "oracle must be a mapping of exactly source, independence, authority"))
    else:
        if not _nonempty_string(oracle["source"]):
            out.append(Violation(line, "oracle.source must be a non-empty string"))
        for key in ("independence", "authority"):
            if oracle[key] not in GRADES:
                out.append(Violation(line, f"oracle.{key} {oracle[key]!r} not in high|medium|low"))
    if item["kind"] not in CLAIM_KINDS:
        out.append(Violation(line, f"kind {item['kind']!r} not in {'|'.join(CLAIM_KINDS)}"))
    if item["status"] not in STATUSES:
        out.append(Violation(line, f"status {item['status']!r} not in {'|'.join(STATUSES)}"))
    elif kind == "claims" and item["status"] == "superseded":
        out.append(Violation(line, "staged claims cannot be superseded"))
    for key in _CLAIM_LISTS:
        value = item.get(key, [])
        if not isinstance(value, list) or not all(_nonempty_string(v) for v in value):
            out.append(Violation(line, f"{key} must be a list of strings"))
    supersedes = item.get("supersedes")
    if "supersedes" in item and not (
        isinstance(supersedes, list) and supersedes and all(_nonempty_string(v) for v in supersedes)
    ):
        out.append(Violation(line, "supersedes must be a non-empty list of claim ids"))
    elif "supersedes" in item and kind == "claims" and item["status"] != "elicited":
        out.append(Violation(line, "supersedes is allowed only on an elicited claim"))
    if _nonempty_string(item["unit"]) and split_unit(item["unit"]) is None:
        out.append(Violation(line, f"unit {item['unit']!r} is not <module>::<symbol>"))
    if len(out) > before:
        return None
    claim = Claim(
        unit=item["unit"], kind=item["kind"], statement=item["statement"],
        source=oracle["source"], independence=oracle["independence"],
        authority=oracle["authority"], status=item["status"], id=item.get("id"),
        corroborated_by=list(item.get("corroborated_by", [])),
        cited_by=list(item.get("cited_by", [])), supersedes=list(item.get("supersedes", [])),
        line=line,
    )
    if claim.id is not None and not _own_id(claim, claim.id):
        out.append(Violation(line, f"id {claim.id!r} must be oc-{slug(claim.module)}-NNNN"))
    seen: set[str] = set()
    for target in claim.supersedes:
        if target in seen:
            out.append(Violation(line, f"supersedes lists {target} twice"))
        elif not _own_id(claim, target):
            out.append(Violation(line, f"supersedes id {target!r} must be oc-{slug(claim.module)}-NNNN"))
        seen.add(target)
    return None if len(out) > before else claim


def _own_id(claim: Claim, text: str) -> bool:
    """``text`` has the claim id form for ``claim``'s own module."""
    match = _CLAIM_ID.match(text)
    return match is not None and match.group(1) == slug(claim.module)


def _claim_set_rules(claims: list[Claim], kind: str, out: list[Violation]) -> None:
    ids: set[str] = set()
    keys: set[tuple[str, str, str]] = set()
    for claim in claims:
        if claim.id is not None:
            if claim.id in ids:
                out.append(Violation(claim.line, f"duplicate id {claim.id}"))
            ids.add(claim.id)
        if claim.key in keys:
            out.append(Violation(claim.line, "duplicate claim (same unit, kind and statement)"))
        keys.add(claim.key)
    if kind == "oracle-ledger":
        _supersedes_rules(claims, out)


def _supersedes_rules(claims: list[Claim], out: list[Violation]) -> None:
    """FR-3 (0097): a ledger claim's ``supersedes`` names superseded claims of its unit."""
    by_id = {c.id: c for c in claims if c.id is not None}
    for claim in claims:
        if not claim.supersedes:
            continue
        if claim.status not in KEPT_STATUSES:
            out.append(Violation(claim.line, "supersedes is allowed only on an elicited or confirmed claim"))
        for target_id in claim.supersedes:
            target = by_id.get(target_id)
            if target is None:
                out.append(Violation(claim.line, f"supersedes {target_id}: no such claim"))
            elif target is claim:
                out.append(Violation(claim.line, f"supersedes {target_id}: a claim cannot supersede itself"))
            elif target.unit != claim.unit:
                out.append(Violation(claim.line, f"supersedes {target_id}: claim is on another unit"))
            elif target.status != "superseded":
                out.append(Violation(claim.line, f"supersedes {target_id}: claim is not superseded"))


# --------------------------------------------------------------------------- frozen-net


def parse_frozen_net(text: str) -> tuple[list[tuple[str, str]] | None, list[Violation]]:
    out: list[Violation] = []
    entries: list[tuple[str, str]] = []
    seen: set[str] = set()
    for line_number, line in enumerate(text.splitlines(), start=1):
        if not line.strip():
            continue
        if line.startswith("#"):
            fmt = _NET_FORMAT.match(line)
            match = _FORMAT.match(fmt.group(1)) if fmt else None
            if fmt and (match is None or match.group(1) != "frozen-net"):
                out.append(Violation(line_number, f"format {fmt.group(1)!r} is not frozen-net/1"))
            elif match and match.group(2) != "1":
                raise UsageError(f"unknown frozen-net format version {match.group(2)}")
            continue
        entry = _NET_ENTRY.match(line)
        if entry is None:
            out.append(Violation(line_number, "entry must be <absolute path><TAB><64 lowercase hex sha256>"))
            continue
        if entry.group(1) in seen:
            out.append(Violation(line_number, f"duplicate path {entry.group(1)}"))
        seen.add(entry.group(1))
        entries.append((entry.group(1), entry.group(2)))
    return (entries if not out else None), out


# --------------------------------------------------------------------------- packet

_FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})")
# An ATX level-2 heading: up to three leading spaces, optional closing #s.
_ITEM = re.compile(r"^ {0,3}##(?:[ \t]+(.*?))?(?:[ \t]+#+)?[ \t]*$")
_RETIRES = re.compile(r"^Retires:(.*)$")
_RETIRE_ID = re.compile(r"^oc-[^\s,]+-\d{4,}$")
_NO_RETIRES = "the first non-blank line must be Retires: <id>, ... or Retires: none"


def parse_packet(text: str) -> tuple[dict[str, frozenset[str]] | None, list[Violation]]:
    """An elicitation packet: each ``## <item>`` heading → the ids its ``Retires:`` line lists.

    Lines inside ``` and ~~~ fences or HTML comments are not shown to the human
    as headings, so they are neither items nor ``Retires:`` lines. Items are
    keyed by their heading text with surrounding whitespace stripped."""
    out: list[Violation] = []
    lines = text.splitlines()
    if not _md_marker(lines, "packet", out):
        return None, out
    items: dict[str, frozenset[str]] = {}
    fence: str | None = None
    comment = False
    opened_at = 0
    pending: tuple[str, int] | None = None  # an item heading still waiting for its Retires line
    for number, line in enumerate(lines[1:], start=2):
        if fence is not None:
            closer = _FENCE.match(line)
            if closer and closer.group(1)[0] == fence[0] and len(closer.group(1)) >= len(fence) \
                    and not line.strip()[len(closer.group(1)):]:
                fence = None
            continue
        if comment:
            comment = "-->" not in line
            continue
        if pending is not None and line.strip():
            name, heading_line = pending
            pending = None
            retires = _RETIRES.match(line.strip())
            if retires is not None:
                items[name] = _retired_ids(retires.group(1), number, out)
                continue
            out.append(Violation(heading_line, f"item {name!r}: {_NO_RETIRES}"))
        opener = _FENCE.match(line)
        if opener:
            fence, opened_at = opener.group(1), number
            continue
        if "<!--" in line and "-->" not in line.split("<!--", 1)[1]:
            comment, opened_at = True, number
            continue
        heading = _ITEM.match(line)
        if heading:
            name = (heading.group(1) or "").strip()
            if not name:
                out.append(Violation(number, "item heading is empty"))
            elif name in items:
                out.append(Violation(number, f"duplicate item {name!r}"))
            else:
                items[name] = frozenset()
                pending = (name, number)
    if pending is not None:
        out.append(Violation(pending[1], f"item {pending[0]!r}: {_NO_RETIRES}"))
    if fence is not None:
        out.append(Violation(opened_at, "unclosed code fence"))
    if comment:
        out.append(Violation(opened_at, "unclosed HTML comment"))
    return (items if not out else None), out


def _retired_ids(text: str, line: int, out: list[Violation]) -> frozenset[str]:
    value = text.strip()
    if value == "none":
        return frozenset()
    ids = [part.strip() for part in value.split(",")]
    bad = [i for i in ids if not _RETIRE_ID.match(i)]
    if bad:
        out.append(Violation(line, "Retires: must list claim ids oc-<slug>-NNNN separated by commas, "
                                   f"or none (bad: {', '.join(bad) or 'empty'})"))
    return frozenset(ids)


# --------------------------------------------------------------------------- assessment

ASSESSMENT_SECTIONS = ("## Target", "## Seams", "## Risk", "## Oracle coverage", "## Artifacts")


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def _counts(value: Any, keys: tuple[str, ...]) -> bool:
    return isinstance(value, dict) and set(value) == set(keys) and all(
        _is_int(value[k]) for k in keys
    )


def check_assessment_json(data: Any) -> list[str]:
    """Return one message per shape breach of an assessment/1 JSON report."""
    errors: list[str] = []
    top = ("format", "target", "head", "backlog_sha256", "seams", "modules", "artifacts")
    if not isinstance(data, dict) or set(data) != set(top):
        return [f"top level must have exactly the keys {', '.join(top)}"]
    if not isinstance(data["target"], str) or not is_module(data["target"]):
        errors.append("target must be a root-relative module path")
    if data["head"] is not None and not (isinstance(data["head"], str) and _HEX40.match(data["head"])):
        errors.append("head must be 40 lowercase hex or null")
    if not (isinstance(data["backlog_sha256"], str) and _HEX64.match(data["backlog_sha256"])):
        errors.append("backlog_sha256 must be 64 lowercase hex")
    seams = data["seams"]
    seam_keys = ("units", "by_dependency_class", "by_seam_type", "enabling_points")
    if not isinstance(seams, dict) or set(seams) != set(seam_keys):
        errors.append(f"seams must have exactly {', '.join(seam_keys)}")
    else:
        if not _is_int(seams["units"]):
            errors.append("seams.units must be a non-negative integer")
        if not _counts(seams["by_dependency_class"], DEPENDENCY_CLASSES):
            errors.append("seams.by_dependency_class must count PURE, IO, HIDDEN")
        if not _counts(seams["by_seam_type"], SEAM_TYPES):
            errors.append("seams.by_seam_type must count every seam type")
        points = seams["enabling_points"]
        if not (isinstance(points, list) and all(isinstance(p, str) and split_unit(p) for p in points)
                and points == sorted(set(points))):
            errors.append("seams.enabling_points must be a sorted list of distinct units")
    errors.extend(_check_modules(data["modules"]))
    artifacts = data["artifacts"]
    if not isinstance(artifacts, dict) or set(artifacts) != {"seam_map", "risk_backlog", "oracle_ledger"}:
        errors.append("artifacts must have exactly seam_map, risk_backlog, oracle_ledger")
    elif not (isinstance(artifacts["seam_map"], str) and isinstance(artifacts["risk_backlog"], str)
              and (artifacts["oracle_ledger"] is None or isinstance(artifacts["oracle_ledger"], str))):
        errors.append("artifacts paths must be strings (oracle_ledger may be null)")
    return errors


def _check_modules(modules: Any) -> list[str]:
    if not isinstance(modules, list):
        return ["modules must be a list"]
    errors: list[str] = []
    module_keys = {"module", "wave", "rank", "score", "coverage"}
    ranks: list[int] = []
    for index, entry in enumerate(modules):
        where = f"modules[{index}]"
        if not isinstance(entry, dict) or set(entry) != module_keys:
            errors.append(f"{where} must have exactly {', '.join(sorted(module_keys))}")
            continue
        if not isinstance(entry["module"], str) or not is_module(entry["module"]):
            errors.append(f"{where}.module must be a module path")
        if entry["wave"] not in (1, 2, 3) or isinstance(entry["wave"], bool):
            errors.append(f"{where}.wave must be 1, 2 or 3")
        if not _is_int(entry["rank"]) or entry["rank"] < 1:
            errors.append(f"{where}.rank must be a positive integer")
        else:
            ranks.append(entry["rank"])
        score = entry["score"]
        if isinstance(score, bool) or not isinstance(score, (int, float)) or score < 0:
            errors.append(f"{where}.score must be a non-negative number")
        coverage = entry["coverage"]
        cov_keys = {"status", "claims", "by_status", "by_independence"}
        if not isinstance(coverage, dict) or set(coverage) != cov_keys:
            errors.append(f"{where}.coverage must have exactly {', '.join(sorted(cov_keys))}")
            continue
        if coverage["status"] not in ("covered", "weak"):
            errors.append(f"{where}.coverage.status must be covered or weak")
        if not _counts(coverage["by_status"], STATUSES):
            errors.append(f"{where}.coverage.by_status must count all six statuses")
        if not _counts(coverage["by_independence"], GRADES):
            errors.append(f"{where}.coverage.by_independence must count high, medium, low")
        if not _is_int(coverage["claims"]) or (
            _counts(coverage["by_status"], STATUSES)
            and coverage["claims"] != sum(coverage["by_status"].values())
        ):
            errors.append(f"{where}.coverage.claims must equal the sum of by_status")
    if ranks != sorted(ranks):
        errors.append("modules must be sorted by rank")
    return errors


def parse_assessment(path: Path, text: str) -> list[Violation]:
    if path.suffix == ".json":
        try:
            data = json.loads(text)
        except json.JSONDecodeError as exc:
            return [Violation(exc.lineno, f"not JSON: {exc.msg}")]
        fmt = data.get("format") if isinstance(data, dict) else None
        match = _FORMAT.match(fmt) if isinstance(fmt, str) else None
        if match is None or match.group(1) != "assessment":
            return [Violation(1, "format must be assessment/1")]
        if match.group(2) != "1":
            raise UsageError(f"unknown assessment format version {match.group(2)}")
        return [Violation(1, message) for message in check_assessment_json(data)]
    if path.suffix == ".md":
        out: list[Violation] = []
        lines = text.splitlines()
        if not _md_marker(lines, "assessment", out):
            return out
        position = 0
        for heading in ASSESSMENT_SECTIONS:
            try:
                position = lines.index(heading, position) + 1
            except ValueError:
                out.append(Violation(1, f"missing section {heading!r} (sections in order: "
                                        + ", ".join(ASSESSMENT_SECTIONS) + ")"))
        return out
    raise UsageError("an assessment is a .json or .md file")


# --------------------------------------------------------------------------- entry points


def violations_for(kind: str, path: Path) -> list[Violation]:
    """Validate ``path`` as ``kind``. Raises UsageError for exit-2 conditions."""
    if kind not in KINDS:
        raise UsageError(f"unknown kind {kind!r} (one of {', '.join(KINDS)})")
    text = _read(path)
    if kind == "seam-map":
        return parse_seam_map(text)[1]
    if kind == "risk-backlog":
        return parse_backlog(text)[1]
    if kind in ("oracle-ledger", "claims"):
        return parse_claims(text, kind)[1]
    if kind == "frozen-net":
        return parse_frozen_net(text)[1]
    if kind == "packet":
        return parse_packet(text)[1]
    return parse_assessment(path, text)


def load_seam_map(path: Path) -> SeamMap:
    seam_map, out = parse_seam_map(_read(path))
    if seam_map is None:
        raise Invalid(path, out)
    return seam_map


def load_backlog(path: Path) -> Backlog:
    backlog, out = parse_backlog(_read(path))
    if backlog is None:
        raise Invalid(path, out)
    return backlog


def load_claims(path: Path, kind: str) -> list[Claim]:
    claims, out = parse_claims(_read(path), kind)
    if claims is None:
        raise Invalid(path, out)
    return claims


def load_packet(path: Path) -> dict[str, frozenset[str]]:
    items, out = parse_packet(_read(path))
    if items is None:
        raise Invalid(path, out)
    return items


def project_root() -> Path:
    """``$CLAUDE_PROJECT_DIR``, else the working directory (FR-2)."""
    return Path(os.environ.get("CLAUDE_PROJECT_DIR") or os.getcwd()).resolve()


def contained(raw: str, root: Path) -> Path:
    """``raw`` resolved against ``root``; UsageError when it lies outside (NFR-1)."""
    path = Path(raw)
    resolved = (path if path.is_absolute() else root / path).resolve()
    if not resolved.is_relative_to(root):
        raise UsageError(f"path lies outside the project root {root}")
    return resolved


def main(argv: list[str] | None = None, root: Path | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if len(args) != 2:
        print("usage: validate_artifact.py <kind> <path>", file=sys.stderr)
        return 2
    kind, raw = args
    try:
        path = contained(raw, (root or project_root()).resolve())
        violations = violations_for(kind, path)
    except UsageError as exc:
        print(f"{raw}: {exc}", file=sys.stderr)
        return 2
    for violation in violations:
        print(f"{raw}:{violation.line}: {violation.rule}")
    return 1 if violations else 0


if __name__ == "__main__":
    sys.exit(main())
