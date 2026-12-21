"""Per-run directory for tool by-products (ticket 0099, FR-1).

A gate run must leave the graded checkout exactly as it found it, or its stamp
could never match: coverage data, bytecode and tool caches would otherwise land
in the tree whenever a project's ``.gitignore`` does not cover them. While
:data:`RUN_DIR` is set (by ``gate_run_on_dir``, under the git common directory),
every Python gate subprocess and every coverage run sends them there instead.
Unset, gates behave as before.
"""
from __future__ import annotations

import contextvars
import os
import shutil
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

RUN_DIR: contextvars.ContextVar[Path | None] = contextvars.ContextVar("gate_run_dir", default=None)


def env() -> dict[str, str] | None:
    """The environment for a gate subprocess: None (inherit) unless a run dir is set."""
    run = RUN_DIR.get()
    if run is None:
        return None
    return {
        **os.environ,
        "COVERAGE_FILE": str(run / "coverage" / ".coverage"),
        "PYTHONPYCACHEPREFIX": str(run / "pycache"),
        "RUFF_CACHE_DIR": str(run / "ruff"),
        "MYPY_CACHE_DIR": str(run / "mypy"),
    }


def env_kwargs() -> dict[str, Any]:
    """``{"env": ...}`` while a run dir is set, else ``{}`` (so injected runners keep working)."""
    e = env()
    return {} if e is None else {"env": e}


def node_coverage_flags(tool: str) -> list[str]:
    """nyc/c8 flags that keep their temp and report directories out of the tree."""
    run = RUN_DIR.get()
    if run is None:
        return []
    temp, reports = str(run / f"{tool}-temp"), str(run / f"{tool}-reports")
    if tool == "nyc":
        return ["--temp-dir", temp, "--report-dir", reports]
    if tool == "c8":
        return ["--temp-directory", temp, "--reports-dir", reports]
    return []


@contextmanager
def run_outputs(common_dir: Path | None) -> Iterator[Path | None]:
    """Set :data:`RUN_DIR` to a fresh directory under ``common_dir`` for one run,
    removed afterwards. Without a common directory nothing changes."""
    if common_dir is None:
        yield None
        return
    base = Path(common_dir) / "harness" / "gate-runs"
    base.mkdir(parents=True, exist_ok=True)
    run = Path(tempfile.mkdtemp(prefix="run-", dir=base))
    (run / "coverage").mkdir()
    token = RUN_DIR.set(run)
    try:
        yield run
    finally:
        RUN_DIR.reset(token)
        shutil.rmtree(run, ignore_errors=True)
