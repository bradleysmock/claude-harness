"""Ticket 0111: budget tests time this process's CPU, best of a few runs, and a
guard keeps new single-shot wall-clock budget tests out of the suite."""
from __future__ import annotations

import inspect
import textwrap
import time
from pathlib import Path

import pytest
from timing_support import best_of, budget_tests

TESTS = Path(__file__).resolve().parent

# Subprocess "did not hang" bounds: generous, and not what best_of measures.
ALLOWED = {
    "test_0078_autopilot_watch_cli.py::test_stop_mid_dispatch_terminates_child_and_keeps_log_entry",
    "test_0095_parallel_test_gate.py::test_failed_xdist_install_still_launches_promptly",
    "test_0099_hook.py::test_two_worktrees_check_in_under_ten_seconds",
}


def scripted(*readings: float):
    it = iter(readings)
    return lambda: next(it)


class Calls:
    def __init__(self) -> None:
        self.n = 0

    def __call__(self) -> None:
        self.n += 1


# ── FR-1: best_of ───────────────────────────────────────────────────────────

def test_best_of_stops_at_the_first_sample_under_budget() -> None:
    fn = Calls()
    # samples 0.5, then 0.25 (exactly the budget, in binary too: keeps going), then 0.125
    assert 1.25 - 1.0 == 0.25
    clock = scripted(0.0, 0.5, 1.0, 1.25, 2.0, 2.125, 9.0, 9.0)
    assert best_of(fn, budget=0.25, repeats=5, clock=clock) == 0.125
    assert fn.n == 3


def test_best_of_returns_the_minimum_when_none_is_under() -> None:
    fn = Calls()
    clock = scripted(0.0, 0.5, 1.0, 1.3, 2.0, 2.4)
    assert best_of(fn, budget=0.1, repeats=3, clock=clock) == pytest.approx(0.3)
    assert fn.n == 3


def test_best_of_rejects_zero_repeats() -> None:
    with pytest.raises(ValueError):
        best_of(Calls(), budget=1.0, repeats=0)


def test_best_of_measures_cpu_time_by_default() -> None:
    assert inspect.signature(best_of).parameters["clock"].default is time.process_time


# ── FR-3: the guard ─────────────────────────────────────────────────────────

def _scan(tmp_path: Path, source: str) -> list[str]:
    path = tmp_path / "test_planted.py"
    path.write_text(textwrap.dedent(source), encoding="utf-8")
    return budget_tests(path)


def test_no_wall_clock_budget_tests() -> None:
    found = {f"{p.relative_to(TESTS)}::{name}"
             for p in sorted(TESTS.rglob("*.py")) for name in budget_tests(p)}
    assert found - ALLOWED == set(), "time budgets with timing_support.best_of instead"


def test_the_allowlist_names_real_tests() -> None:
    for entry in ALLOWED:
        file, name = entry.split("::")
        assert name in budget_tests(TESTS / file), f"stale exemption: {entry}"


_CLOCKS = [f"{c}{ns}" for c in ("perf_counter", "monotonic", "time", "process_time", "thread_time")
           for ns in ("", "_ns")]


@pytest.mark.parametrize("clock", _CLOCKS)
def test_the_scanner_flags_every_clock(tmp_path: Path, clock: str) -> None:
    assert _scan(tmp_path, f"""
        import time
        def test_x():
            start = time.{clock}()
            assert time.{clock}() - start < 5
    """) == ["test_x"]


@pytest.mark.parametrize("source", [
    # `<` and `<=` with a literal
    "import time\ndef test_x():\n    s = time.perf_counter()\n    assert time.perf_counter() - s < 0.1\n",
    "import time\ndef test_x():\n    s = time.perf_counter()\n    assert time.perf_counter() - s <= 0.1\n",
    # reversed `>` and `>=`
    "import time\ndef test_x():\n    s = time.monotonic()\n    assert 0.1 > time.monotonic() - s\n",
    "import time\ndef test_x():\n    s = time.monotonic()\n    assert 0.1 >= time.monotonic() - s\n",
    # a named module-level constant
    "import time\nBUDGET = 0.05\ndef test_x():\n    s = time.time()\n    e = time.time() - s\n    assert e < BUDGET\n",
    # imports and aliases
    "from time import perf_counter\ndef test_x():\n    s = perf_counter()\n    assert perf_counter() - s < 1\n",
    "from time import perf_counter as pc\ndef test_x():\n    s = pc()\n    assert pc() - s < 1\n",
    "import time as t\ndef test_x():\n    s = t.perf_counter()\n    assert t.perf_counter() - s < 1\n",
    # a method in a test class
    "import time\nclass TestX:\n    def test_x(self):\n        s = time.perf_counter()\n        assert time.perf_counter() - s < 1\n",
], ids=["lt", "le", "gt-reversed", "ge-reversed", "named-constant", "from-import",
        "from-import-alias", "module-alias", "class-method"])
def test_the_scanner_flags_a_planted_budget_test(tmp_path: Path, source: str) -> None:
    assert _scan(tmp_path, source) == ["test_x"]


@pytest.mark.parametrize("source", [
    # a clock compared with another name
    "import time\ndef test_x():\n    started = time.monotonic()\n    finished = time.monotonic()\n"
    "    assert finished >= started\n",
    # `==` on a clock-derived value
    "import time\ndef test_x():\n    s = time.perf_counter()\n    assert round(time.perf_counter() - s) == 0\n",
    # a clock read with no assert
    "import time\ndef test_x():\n    time.perf_counter()\n",
    # `<` against a non-constant expression
    "import time\ndef test_x():\n    s = time.perf_counter()\n    limit = s + 1\n    assert time.perf_counter() < limit\n",
    # a budget assert but no clock read (what best_of callers look like)
    "def test_x():\n    elapsed = 0.01\n    assert elapsed < 0.05\n",
], ids=["name-vs-name", "equality", "no-assert", "non-constant", "no-clock"])
def test_the_scanner_ignores_non_budget_clock_use(tmp_path: Path, source: str) -> None:
    assert _scan(tmp_path, source) == []
