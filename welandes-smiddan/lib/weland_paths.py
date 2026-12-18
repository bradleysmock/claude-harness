"""Every location, ref and environment knob Weland's copied modules use (ticket 0094, FR-5).

The copies of code-harness modules take their paths from here instead of from
``.tickets/``, ``.harness.toml`` or ``.harness/``, so a project can run both
plugins without one reading or writing the other's state. Weland owns this
module; ``tools/drift.py`` never compares it with code-harness.
"""

from __future__ import annotations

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
