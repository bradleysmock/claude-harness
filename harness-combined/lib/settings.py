"""Typed access to project settings in `.harness.toml` (ticket 0086).

`.harness.toml` is committed and team-visible; `.harness/local.toml` is a
per-clone override that wins per key. Both are read from the directory the
caller names — callers pass the main checkout's project dir so a worktree sees
the same settings as the main checkout. Stdlib only (plus the `tomli` backport).
"""
from __future__ import annotations

import json
import os
import re
import sys
import tempfile
from pathlib import Path
from typing import Any

if sys.version_info >= (3, 11):
    import tomllib
else:
    import tomli as tomllib

SETTINGS_FILE = ".harness.toml"
LOCAL_SETTINGS_FILE = ".harness/local.toml"

_TABLE_HEADER = re.compile(r"^\s*\[")
_WORKTREES_HEADER = re.compile(r"^\s*\[\s*worktrees\s*\]\s*(#.*)?$")


class SettingsError(RuntimeError):
    """A settings file is unreadable or malformed — always fail closed."""


def _parse(text: str, path: Path) -> dict[str, Any]:
    try:
        return tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        raise SettingsError(f"malformed settings file {path}: {exc}") from exc


def _read(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return ""
    except (OSError, UnicodeDecodeError) as exc:
        raise SettingsError(f"cannot read settings file {path}: {exc}") from exc


def read_table(path: Path, name: str) -> dict[str, Any]:
    """The `[name]` table of the TOML file at `path`; empty when absent."""
    table = _parse(_read(path), path).get(name, {})
    if not isinstance(table, dict):
        raise SettingsError(f"malformed settings file {path}: [{name}] is not a table")
    return table


def load_worktree_dir(project_dir: Path, *, use_local: bool = True) -> str | None:
    """The configured `[worktrees] dir`, or None when unset."""
    names = [SETTINGS_FILE] + ([LOCAL_SETTINGS_FILE] if use_local else [])
    value: str | None = None
    for name in names:
        path = project_dir / name
        table = read_table(path, "worktrees")
        if "dir" in table:
            if not isinstance(table["dir"], str):
                raise SettingsError(f"malformed settings file {path}: worktrees.dir is not a string")
            value = table["dir"]
    return value


def write_worktree_dir(project_dir: Path, value: str) -> bool:
    """Persist `[worktrees] dir` in `.harness.toml`; False when already set to `value`.

    An existing `[worktrees]` table is replaced, everything else is preserved.
    The candidate file is parsed before anything is written, and the write is
    atomic, so a rejected or interrupted write leaves the original intact."""
    path = project_dir / SETTINGS_FILE
    if path.exists() and read_table(path, "worktrees").get("dir") == value:
        return False
    # A TOML basic string and a JSON string share their escape syntax.
    block = ["[worktrees]", f"dir = {json.dumps(value)}"]
    lines = _read(path).splitlines()
    start = next((i for i, ln in enumerate(lines) if _WORKTREES_HEADER.match(ln)), None)
    if start is None:
        if lines and lines[-1].strip():
            lines.append("")
        lines += block
    else:
        end = next(
            (i for i in range(start + 1, len(lines)) if _TABLE_HEADER.match(lines[i])),
            len(lines),
        )
        # Blank and comment lines just above the next header belong to it.
        while end > start + 1 and lines[end - 1].strip()[:1] in ("", "#"):
            end -= 1
        lines[start:end] = block
    candidate = "\n".join(lines) + "\n"
    if _parse(candidate, path).get("worktrees", {}).get("dir") != value:
        raise SettingsError(f"refusing to write {path}: the result would not set worktrees.dir")
    handle, tmp = tempfile.mkstemp(dir=project_dir, prefix=".harness.toml.")
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as stream:
            stream.write(candidate)
        os.chmod(tmp, path.stat().st_mode if path.exists() else 0o644)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)
    return True
