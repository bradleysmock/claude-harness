"""Plugin-set configuration files (FR-4)."""

from __future__ import annotations

import tomllib
from pathlib import Path

from .model import PluginSet

#: Removed from every revision before it is mounted (FR-3). Matched by name at
#: any depth. A config may add to these but never remove them.
DEFAULT_STRIP_DIRS = (".tickets", "tests", "docs", "fixtures", "__pycache__", ".venv", "harness-evaluator")
DEFAULT_STRIP_FILES = (
    "README.md",
    "CHANGELOG.md",
    "CLAUDE.md",
    "HARNESS-QUICKSTART.md",
    "conftest.py",
    "test_*.py",
    "*_test.py",
    "pyrightconfig.json",
)


def load_plugin_set(path: Path) -> PluginSet:
    with path.open("rb") as fh:
        raw = tomllib.load(fh)
    plugins = tuple(raw["plugins"])
    if not plugins:
        raise ValueError(f"{path}: plugins must be non-empty")
    return PluginSet(
        name=raw.get("name", path.stem),
        plugins=plugins,
        commands=dict(raw["commands"]),
        strip_dirs=DEFAULT_STRIP_DIRS + tuple(raw.get("strip_dirs", ())),
        strip_files=DEFAULT_STRIP_FILES + tuple(raw.get("strip_files", ())),
    )
