"""Time budgets that other processes' load cannot fail (ticket 0111).

``best_of`` measures this process's CPU time, not wall clock: a machine loaded by
parallel gates inflates every back-to-back wall-clock sample alike, but leaves a
CPU-bound workload's own CPU time about the same, so a real slowdown (a ReDoS, a
quadratic loop) still shows. Taking the best of a few runs filters out GC pauses
and cold caches; because later runs are warm, a budget bounds the warm path.

``budget_tests`` is the guard's scanner: it names the test functions in a file
that read a clock and assert a budget comparison themselves, the single-shot
shape ``best_of`` replaces.
"""
from __future__ import annotations

import ast
import math
import time
from collections.abc import Callable
from pathlib import Path

_CLOCKS = frozenset(f"{name}{ns}" for name in
                    ("perf_counter", "monotonic", "time", "process_time", "thread_time")
                    for ns in ("", "_ns"))


def best_of(fn: Callable[[], object], *, budget: float, repeats: int = 5,
            clock: Callable[[], float] = time.process_time) -> float:
    """Time up to ``repeats`` calls of ``fn`` with ``clock``: the first sample
    strictly under ``budget``, or else the smallest sample."""
    if repeats < 1:
        raise ValueError(f"repeats must be at least 1, not {repeats}")
    best = math.inf
    for _ in range(repeats):
        start = clock()
        fn()
        sample = clock() - start
        if sample < budget:
            return sample
        best = min(best, sample)
    return best


def _is_number(node: ast.expr, constants: set[str]) -> bool:
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub):
        node = node.operand
    if isinstance(node, ast.Name):
        return node.id in constants
    return (isinstance(node, ast.Constant) and isinstance(node.value, (int, float))
            and not isinstance(node.value, bool))


def _module_constants(tree: ast.Module) -> set[str]:
    names: set[str] = set()
    for stmt in tree.body:
        targets = (stmt.targets if isinstance(stmt, ast.Assign)
                   else [stmt.target] if isinstance(stmt, ast.AnnAssign) and stmt.value else [])
        value = getattr(stmt, "value", None)
        if value is not None and _is_number(value, set()):
            names.update(t.id for t in targets if isinstance(t, ast.Name))
    return names


def _clock_names(tree: ast.Module) -> tuple[set[str], set[str]]:
    """(names bound to the ``time`` module, bare names bound to one of its clocks)."""
    modules: set[str] = set()
    bare: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            modules.update(a.asname or a.name for a in node.names if a.name == "time")
        elif isinstance(node, ast.ImportFrom) and node.module == "time":
            bare.update(a.asname or a.name for a in node.names if a.name in _CLOCKS)
    return modules, bare


def _reads_clock(fn: ast.AST, modules: set[str], bare: set[str]) -> bool:
    for node in ast.walk(fn):
        if not isinstance(node, ast.Call):
            continue
        f = node.func
        if isinstance(f, ast.Name) and f.id in bare:
            return True
        if (isinstance(f, ast.Attribute) and f.attr in _CLOCKS
                and isinstance(f.value, ast.Name) and f.value.id in modules):
            return True
    return False


def _asserts_budget(fn: ast.AST, constants: set[str]) -> bool:
    for node in ast.walk(fn):
        if not isinstance(node, ast.Assert):
            continue
        for compare in ast.walk(node.test):
            if not isinstance(compare, ast.Compare):
                continue
            operands = [compare.left, *compare.comparators]
            for op, left, right in zip(compare.ops, operands, operands[1:]):
                if isinstance(op, (ast.Lt, ast.LtE)) and _is_number(right, constants):
                    return True
                if isinstance(op, (ast.Gt, ast.GtE)) and _is_number(left, constants):
                    return True
    return False


def budget_tests(path: Path) -> list[str]:
    """Names of the ``test_*`` functions and methods in ``path`` that read a
    clock and assert a budget comparison against a number."""
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    constants = _module_constants(tree)
    modules, bare = _clock_names(tree)
    return [node.name for node in ast.walk(tree)
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
            and node.name.startswith("test_")
            and _reads_clock(node, modules, bare) and _asserts_budget(node, constants)]
