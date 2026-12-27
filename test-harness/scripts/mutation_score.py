#!/usr/bin/env python3
"""Read a mutation engine's report and gate on its score (ticket 0106).

    mutation_score.py <mutmut|stryker|pit> <report> <kill target percent> [--files a,b]
    mutation_score.py --pit-classes   (changed paths on stdin → PIT targetClasses)

Exit 0: the score meets the target. Exit 1: below it, zero mutants, or a report
that is missing or cannot be parsed. Nothing here guesses a score: what cannot
be measured fails.

Formats: mutmut 2.x ``mutmut junitxml --untested-policy=failure
--suspicious-policy=failure`` (a ``<failure>`` or ``<error>`` is not detected, a
``<skipped>`` is not counted; a mutmut timeout is an ``<error>``, so unlike
Stryker and PIT it counts as not detected, which is the conservative reading; ``--files`` keeps only mutants of those files, so a
cache left from other runs does not count); Stryker's JSON report
(mutation-testing-report schema, ``files.*.mutants[].status``); PIT's
``mutations.xml``. A kill target of 1 or less is refused: it is a fraction
someone forgot to turn into a percentage.
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from typing import NamedTuple
from xml.etree import ElementTree  # nosec B405 - reads reports the gate's own engine just wrote


class ReportError(Exception):
    """The report is missing or cannot be read."""


class Score(NamedTuple):
    detected: int
    total: int

    @property
    def percent(self) -> float:
        return 100.0 * self.detected / self.total


def _xml(path: Path) -> ElementTree.Element:
    try:
        return ElementTree.parse(path).getroot()  # nosec B314 - the engine's own local report
    except (OSError, ElementTree.ParseError) as exc:
        raise ReportError(f"{path}: {exc}") from exc


def mutmut(path: Path, files: set[str] | None = None) -> Score:
    cases = [c for c in _xml(path).iter("testcase")
             if files is None or c.get("file") in files]
    counted = [c for c in cases if c.find("skipped") is None]
    survived = sum(1 for c in counted if c.find("failure") is not None or c.find("error") is not None)
    return Score(len(counted) - survived, len(counted))


#: Stryker statuses that are not a test of the suite (the mutant never ran).
_STRYKER_UNCOUNTED = {"CompileError", "RuntimeError", "Ignored", "Pending"}
_STRYKER_DETECTED = {"Killed", "Timeout"}


def stryker(path: Path) -> Score:
    try:
        report = json.loads(path.read_text(encoding="utf-8"))
        mutants = [m for f in report["files"].values() for m in f["mutants"]]
        statuses = [m["status"] for m in mutants]
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        raise ReportError(f"{path}: not a Stryker JSON report: {exc}") from exc
    counted = [s for s in statuses if s not in _STRYKER_UNCOUNTED]
    return Score(sum(1 for s in counted if s in _STRYKER_DETECTED), len(counted))


def pit(path: Path) -> Score:
    root = _xml(path)
    if root.tag != "mutations":
        raise ReportError(f"{path}: not a PIT mutations.xml (root <{root.tag}>)")
    counted = [m for m in root.iter("mutation") if m.get("status") != "NON_VIABLE"]
    return Score(sum(1 for m in counted if m.get("detected") == "true"), len(counted))


ENGINES = {"mutmut": mutmut, "stryker": stryker, "pit": pit}
_JVM_SOURCE = re.compile(r"(?:^|/)src/main/(?:java|kotlin)/(.+)\.(?:java|kt)$")


def pit_classes(paths: list[str]) -> str:
    """PIT ``targetClasses`` for the changed JVM sources among ``paths``."""
    classes = []
    for path in paths:
        match = _JVM_SOURCE.search(path.strip())
        if match:
            classes.append(match.group(1).replace("/", "."))
    return ",".join(dict.fromkeys(classes))


def gate(engine: str, report: Path, target: float, files: set[str] | None = None) -> tuple[int, str]:
    """(exit code, message) for ``report`` against ``target`` percent."""
    if engine not in ENGINES:
        return 1, f"unknown engine {engine!r}"
    if target <= 1:
        return 1, (f"Mutation gate FAILED: kill target {target:g} looks like a fraction; "
                   "KILL_TARGET is a percentage (fraction x 100)")
    try:
        score = mutmut(report, files) if engine == "mutmut" else ENGINES[engine](report)
    except ReportError as exc:
        return 1, f"Mutation gate FAILED: cannot read the {engine} report: {exc}"
    if score.total == 0:
        return 1, f"Mutation gate FAILED: {engine} reported zero mutants for changed source"
    passed = score.percent >= target
    message = (f"Mutation gate {'passed' if passed else 'FAILED'}: score {score.percent:.1f}% "
               f"({score.detected}/{score.total}) against a target of {target:g}%")
    return (0 if passed else 1), message


def main(argv: list[str]) -> int:
    if argv == ["--pit-classes"]:
        print(pit_classes(sys.stdin.read().splitlines()))
        return 0
    files: set[str] | None = None
    if len(argv) == 5 and argv[3] == "--files":
        files = {f for f in argv[4].split(",") if f}
        argv = argv[:3]
    if len(argv) != 3:
        print(__doc__, file=sys.stderr)
        return 1
    try:
        target = float(argv[2])
    except ValueError:
        print(f"kill target {argv[2]!r} is not a number", file=sys.stderr)
        return 1
    code, message = gate(argv[0], Path(argv[1]), target, files)
    print(message, file=sys.stderr if code else sys.stdout)
    return code


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
