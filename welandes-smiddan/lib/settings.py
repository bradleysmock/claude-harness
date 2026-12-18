"""Typed access to project settings in `.weland/config.toml` (ticket 0086).

`.weland/config.toml` is committed and team-visible; `.weland/local.toml` is a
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
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from lib import weland_paths

if sys.version_info >= (3, 11):
    import tomllib
else:
    import tomli as tomllib

SETTINGS_FILE = weland_paths.CONFIG_FILE
LOCAL_SETTINGS_FILE = weland_paths.LOCAL_CONFIG_FILE

_TABLE_HEADER = re.compile(r"^\s*\[")
_WORKTREES_HEADER = re.compile(r"^\s*\[\s*worktrees\s*\]\s*(#.*)?$")


class SettingsError(RuntimeError):
    """A settings file is unreadable or malformed — always fail closed."""


DEFAULT_REVIEW_MAX_ROUNDS = 6
MIN_REVIEW_MAX_ROUNDS = 2


@dataclass(frozen=True)
class TicketSettings:
    """`[tickets]` from the committed `.weland/config.toml`."""

    storage: str = "committed"
    epoch: str | None = None
    #: Where `github` mode keeps its issues.
    host: str | None = None
    repo: str | None = None


@dataclass(frozen=True)
class StandardsEntry:
    """One `[[standards]]` mapping: a project-relative folder and its documents."""

    path: str
    files: tuple[str, ...]


def _parse(text: str, path: Path) -> dict[str, Any]:
    try:
        return tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        raise SettingsError(f"malformed settings file {path}: {exc}") from exc


def _read(path: Path) -> str:
    try:
        if not path.exists():
            return ""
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


def load_ticket_override(project_dir: Path) -> str | None:
    """The per-clone override: it may only tighten the mode to `local`."""
    path = project_dir / LOCAL_SETTINGS_FILE
    table = read_table(path, "tickets")
    if not table:
        return None
    if table != {"storage": "local"}:
        raise SettingsError(
            f'{path}: [tickets] may only set storage = "local" here; '
            f"everything else belongs in {SETTINGS_FILE}"
        )
    return "local"


def load_ticket_settings(project_dir: Path) -> TicketSettings:
    """The ticket storage choice in the committed file (the override is separate)."""
    path = project_dir / SETTINGS_FILE
    table = read_table(path, "tickets")
    unknown = set(table) - {"storage", "epoch", "host", "repo"}
    if unknown:
        raise SettingsError(f"{path}: unknown [tickets] key(s): {sorted(unknown)}")
    for key, value in table.items():
        allowed = (str, int) if key == "epoch" else (str,)
        if isinstance(value, bool) or not isinstance(value, allowed) or value == "":
            raise SettingsError(f"malformed settings file {path}: tickets.{key} is not valid")
    epoch = table.get("epoch")
    storage = table.get("storage", "committed")
    host, repo = table.get("host"), table.get("repo")
    if (storage == "github") != (host is not None and repo is not None) or (
        storage != "github" and (host or repo)
    ):
        raise SettingsError(f'{path}: [tickets] host and repo go with storage = "github", both or neither')
    return TicketSettings(
        storage=storage,
        epoch=None if epoch is None else str(epoch),
        host=host,
        repo=repo,
    )


def load_review_max_rounds(project_dir: Path) -> int:
    """`[review] max_rounds` from the committed `.weland/config.toml` (ticket 0091).

    The per-clone override is deliberately not consulted: the cap is a team
    contract. Anything unknown or invalid raises."""
    path = project_dir / SETTINGS_FILE
    table = read_table(path, "review")
    unknown = set(table) - {"max_rounds"}
    if unknown:
        raise SettingsError(f"{path}: unknown [review] key(s): {sorted(unknown)}")
    value = table.get("max_rounds", DEFAULT_REVIEW_MAX_ROUNDS)
    if isinstance(value, bool) or not isinstance(value, int) or value < MIN_REVIEW_MAX_ROUNDS:
        raise SettingsError(
            f"{path}: review.max_rounds must be an integer of at least {MIN_REVIEW_MAX_ROUNDS}"
        )
    return value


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
    """Persist `[worktrees] dir` in `.weland/config.toml`; False when already set to `value`.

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
    _replace(path, candidate)
    return True


def _replace(path: Path, text: str) -> None:
    """Atomically replace `path` with `text`, keeping its mode."""
    handle, tmp = tempfile.mkstemp(dir=path.parent, prefix=f"{path.name}.")
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as stream:
            stream.write(text)
        os.chmod(tmp, path.stat().st_mode if path.exists() else 0o644)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def normalize_entry_path(project_dir: Path, value: str) -> str:
    """`value` as a project-relative posix folder, or raise. Case must match disk."""
    label = f"[[standards]] path {value!r}"
    parts = value.rstrip("/").split("/")
    if os.path.isabs(value) or any(part in ("", ".", "..") for part in parts):
        raise SettingsError(f"{label}: must be a relative folder without '.' or '..'")
    current = project_dir
    for part in parts:
        if not current.is_dir() or part not in os.listdir(current):
            raise SettingsError(f"{label}: no such directory (names are case-sensitive)")
        current = current / part
    if not current.is_dir():
        raise SettingsError(f"{label}: not a directory")
    return "/".join(parts)


def load_standards_entries(project_dir: Path) -> list[StandardsEntry]:
    """`[[standards]]` from the committed `.weland/config.toml`, sorted by path.

    The per-clone override is deliberately not consulted: standards are a team
    contract."""
    path = project_dir / SETTINGS_FILE
    data = _parse(_read(path), path)
    if "standard" in data:
        raise SettingsError(f"{path}: unknown table 'standard' — did you mean [[standards]]?")
    raw = data.get("standards", [])
    if not isinstance(raw, list) or not all(isinstance(item, dict) for item in raw):
        raise SettingsError(f"{path}: standards must be written as [[standards]] tables")
    entries: dict[str, StandardsEntry] = {}
    for item in raw:
        unknown = set(item) - {"path", "files"}
        if unknown:
            raise SettingsError(f"{path}: unknown [[standards]] key(s): {sorted(unknown)}")
        folder, files = item.get("path"), item.get("files")
        if not isinstance(folder, str):
            raise SettingsError(f"{path}: every [[standards]] entry needs a string 'path'")
        if (
            not isinstance(files, list)
            or not files
            or not all(isinstance(name, str) and name for name in files)
        ):
            raise SettingsError(f"{path}: [[standards]] {folder!r} needs a non-empty 'files' list")
        folder = normalize_entry_path(project_dir, folder)
        if folder in entries:
            raise SettingsError(f"{path}: duplicate [[standards]] path {folder!r}")
        entries[folder] = StandardsEntry(folder, tuple(files))
    return [entries[key] for key in sorted(entries)]


def add_standards_entry(project_dir: Path, entry: StandardsEntry) -> bool:
    """Append `entry` to `.weland/config.toml`; False when it is already there.

    A different mapping for the same path is an error rather than an edit."""
    current = {item.path: item for item in load_standards_entries(project_dir)}
    if entry.path in current:
        if current[entry.path] == entry:
            return False
        raise SettingsError(f"[[standards]] already maps {entry.path!r}; edit .weland/config.toml by hand")
    path = project_dir / SETTINGS_FILE
    text = _read(path)
    if text and not text.endswith("\n"):
        text += "\n"
    block = (
        ("\n" if text else "")
        + "[[standards]]\n"
        + f"path = {json.dumps(entry.path)}\n"
        + f"files = {json.dumps(list(entry.files))}\n"
    )
    candidate = text + block
    _parse(candidate, path)
    _replace(path, candidate)
    return True


def set_table_keys(path: Path, name: str, values: dict[str, str | None]) -> None:
    """Replace `[name]` in the TOML file at `path` with `values` (None drops a
    key; an empty table is removed), preserving everything else."""
    header = re.compile(rf"^\s*\[\s*{re.escape(name)}\s*\]\s*(#.*)?$")
    kept = {key: value for key, value in values.items() if value is not None}
    block = [f"[{name}]", *[f"{k} = {json.dumps(v)}" for k, v in kept.items()]] if kept else []
    lines = _read(path).splitlines()
    start = next((i for i, ln in enumerate(lines) if header.match(ln)), None)
    if start is None:
        if block and lines and lines[-1].strip():
            lines.append("")
        lines += block
    else:
        end = next(
            (i for i in range(start + 1, len(lines)) if _TABLE_HEADER.match(lines[i])),
            len(lines),
        )
        while end > start + 1 and lines[end - 1].strip()[:1] in ("", "#"):
            end -= 1
        lines[start:end] = block
    candidate = "".join(f"{line}\n" for line in lines)
    if _parse(candidate, path).get(name, {}) != kept:
        raise SettingsError(f"refusing to write {path}: the result would not set [{name}]")
    path.parent.mkdir(parents=True, exist_ok=True)
    _replace(path, candidate)
