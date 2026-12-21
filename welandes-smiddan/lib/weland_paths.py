"""Every location, ref and environment knob Weland's copied modules use (ticket 0094, FR-5).

The copies of code-harness modules take their paths from here instead of from
``.tickets/``, ``.harness.toml`` or ``.harness/``, so a project can run both
plugins without one reading or writing the other's state. Weland owns this
module; ``tools/drift.py`` never compares it with code-harness.
"""

from __future__ import annotations

import re
from pathlib import Path

#: Weland's per-project state directory, relative to the project root.
STATE_DIR = ".weland"

#: Committed, team-visible settings (code-harness: ``.harness.toml``).
CONFIG_FILE = f"{STATE_DIR}/config.toml"
#: Per-machine settings, never committed (code-harness: ``.harness/local.toml``).
LOCAL_CONFIG_FILE = f"{STATE_DIR}/local.toml"
#: Gate-command overrides and other standards (code-harness: ``.tickets/_standards.md``).
STANDARDS_FILE = f"{STATE_DIR}/_standards.md"
#: Coverage thresholds (code-harness: ``.tickets/_thresholds.yaml``).
THRESHOLDS_FILE = f"{STATE_DIR}/_thresholds.yaml"
#: Failure memory database.
MEMORY_DB = f"{STATE_DIR}/memory.db"
#: Run artifacts written by the ``artifact`` tool and repaired by ``repair_run``.
RESULTS_DIR = f"{STATE_DIR}/results"
#: SARIF output of a full gate run.
SARIF_FILE = f"{STATE_DIR}/results.sarif"
#: Per-run gate logs.
GATE_LOGS_DIR = f"{STATE_DIR}/gate-logs"
#: Cached red-baseline test results, keyed by merge-base SHA.
TEST_BASELINES_DIR = f"{STATE_DIR}/test-baselines"
#: Operator configuration for the standards validator.
VALIDATORS_DIR = f"{STATE_DIR}/validators"
STANDARDS_VALIDATOR_CONFIG = f"{VALIDATORS_DIR}/standards_config.toml"

#: Worktree roots, relative to the main checkout. Two distinct directories: the
#: fallback is used when the default is taken by something that is not Weland's.
WORKTREE_ROOT = ".weland-worktrees"
WORKTREE_FALLBACK_ROOT = ".weland-worktrees-fallback"
#: Branch prefix of Weland worktrees; ``weland/X`` lives in folder ``X``.
WORKTREE_BRANCH_PREFIX = "weland/"
WORKTREE_BRANCH_PREFIXES = (WORKTREE_BRANCH_PREFIX,)
#: Names a worktree folder may never take.
RESERVED_NAMES = frozenset({".git", STATE_DIR, ".tickets", ".harness"})

#: The ledger branch and the subject prefix of its commits.
LEDGER_BRANCH = "weland-ledger"
LEDGER_COMMIT_PREFIX = f"chore({LEDGER_BRANCH})"
LEDGER_INDEX_PREFIX = f"{LEDGER_BRANCH}-idx-"

#: A run's ledger (ticket 0100): ``RUNS_DIR/<run-id>/LEDGER_FILE``, guarded by
#: ``LEDGER_LOCK``; refused lane calls go to ``REJECTIONS_FILE`` beside it.
RUNS_DIR = f"{STATE_DIR}/runs"
LEDGER_FILE = "ledger.jsonl"
LEDGER_LOCK = "ledger.lock"
REJECTIONS_FILE = "rejections.jsonl"
RUN_ID_PATTERN = re.compile(r"[a-z0-9][a-z0-9-]{0,62}")

#: Interpreter used to build the server's virtualenv (code-harness: ``HARNESS_PYTHON``).
ENV_PYTHON = "WELAND_PYTHON"
#: Set to ``1`` to let the secrets gate pass when no scanner is installed.
ENV_ALLOW_MISSING_SECRETS_SCANNER = "WELAND_ALLOW_MISSING_SECRETS_SCANNER"

#: Prefix of temp directories the server creates.
TEMP_PREFIX = "weland_"


def state_dir(project_root: str | Path) -> Path:
    return Path(project_root) / STATE_DIR


def under(project_root: str | Path, relative: str) -> Path:
    """``relative`` (one of the constants above) resolved against ``project_root``."""
    return Path(project_root) / relative


def worktree_folder(branch: str) -> str:
    """Folder name for a Weland branch: ``weland/X`` → ``X``."""
    return branch.removeprefix(WORKTREE_BRANCH_PREFIX)


class RunPathError(ValueError):
    """A run id or run directory that Weland refuses to use."""


def run_dir(project_root: str | Path, run_id: str, *, create: bool = False) -> Path:
    """The resolved directory of run ``run_id``, contained in ``<project>/.weland/runs/``.

    ``create`` makes ``.weland/``, ``.weland/runs/`` and the run directory when
    absent (never anything above ``.weland``); otherwise the directory must exist.
    Each level is checked before the next is created: a symlinked ``.weland``,
    ``runs`` or run directory is refused, and nothing is made through one.
    """
    if not isinstance(run_id, str):
        raise RunPathError(f"invalid run id: got {type(run_id).__name__}, not a string")
    if RUN_ID_PATTERN.fullmatch(run_id) is None:
        shown = repr(run_id[:60]) + ("..." if len(run_id) > 60 else "")
        raise RunPathError(f"invalid run id {shown}")
    root = Path(project_root)
    if not root.is_dir():
        raise RunPathError(f"project root {str(root)!r} is not a directory")
    root = root.resolve(strict=True)
    current = root
    for name in (*Path(RUNS_DIR).parts, run_id):
        level = current / name
        if level.is_symlink():
            raise RunPathError(f"{level.relative_to(root)} is a symlink")
        if not level.exists():
            if not create:
                raise FileNotFoundError(f"run {run_id!r} does not exist")
            level.mkdir(exist_ok=True)  # a concurrent init may make it first
        if not level.is_dir() or level.resolve(strict=True) != level:
            raise RunPathError(f"{level.relative_to(root)} is not a directory under the project")
        current = level
    return current
