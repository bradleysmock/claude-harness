#!/usr/bin/env python3
"""Track Weland's copies of code-harness files (ticket 0094, FR-3, FR-7, FR-8).

Usage:
  drift.py check                 report drift between copied.toml, the source and the copies
  drift.py import <source>...    copy each source file from its HEAD blob (``src=dest`` renames)
  drift.py record <dest>...      re-baseline entries to the source's HEAD blob and the copy's hash

``copied.toml`` (beside this tool's parent directory) names the source root
(``source_root``, relative to the repository top level) and holds one
``[[file]]`` per copy, one ``[[dir]]`` per wholly copied directory, one
``[[owned]]`` per Weland-owned file and one ``[[test_exclude]]`` per excluded
code-harness test. ``copied/patches/<dest>.patch`` is the diff from the source
blob to the copy, absent when they are identical.

``check`` prints sorted ``<KIND> <path>`` lines and never stops early. Exit 2
when not inside the source repository; otherwise 3 when any baseline is
unresolvable, else 1 when it printed anything, else 0.

Standard library only; every git call is an argument list.
"""

from __future__ import annotations

import difflib
import hashlib
import subprocess  # nosec B404 - argument-list git calls only
import sys
import tomllib
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any

PLUGIN = Path(__file__).resolve().parent.parent
MANIFEST = "copied.toml"
PATCHES = PurePosixPath("copied") / "patches"
_GIT_TIMEOUT = 60


class DriftError(Exception):
    """Exit 2: not inside the source repository, or a malformed manifest or argument."""


# --------------------------------------------------------------------------- git


def git(repo: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess[bytes]:
    try:
        result = subprocess.run(  # nosec B603 B607 - fixed git argv, no shell
            ["git", *args], cwd=repo, capture_output=True, timeout=_GIT_TIMEOUT, check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise DriftError(f"git {args[0]} failed: {exc}") from exc
    if check and result.returncode != 0:
        raise DriftError(f"git {' '.join(args)}: {result.stderr.decode(errors='replace').strip()}")
    return result


def head_blob(repo: Path, path: str) -> str | None:
    """Blob id of ``path`` (relative to the top level) at HEAD, or None when absent."""
    result = git(repo, "rev-parse", "--verify", "--quiet", f"HEAD:{path}", check=False)
    if result.returncode != 0:
        return None
    return result.stdout.decode().strip() or None


def blob_bytes(repo: Path, blob: str) -> bytes | None:
    result = git(repo, "cat-file", "blob", blob, check=False)
    return result.stdout if result.returncode == 0 else None


def blob_mode(repo: Path, path: str) -> str:
    out = git(repo, "ls-tree", "HEAD", "--", path).stdout.decode().split()
    return out[0] if out else "100644"


# --------------------------------------------------------------------------- manifest


@dataclass
class FileEntry:
    dest: str
    source: str
    source_blob: str
    dest_sha256: str


@dataclass
class Manifest:
    source_root: str
    files: list[FileEntry] = field(default_factory=list)
    dirs: list[dict[str, Any]] = field(default_factory=list)
    owned: list[dict[str, Any]] = field(default_factory=list)
    test_exclude: list[dict[str, Any]] = field(default_factory=list)

    def by_dest(self) -> dict[str, FileEntry]:
        return {f.dest: f for f in self.files}


def load_manifest(plugin: Path) -> Manifest:
    path = plugin / MANIFEST
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError) as exc:
        raise DriftError(f"{path}: {exc}") from exc
    try:
        return Manifest(
            source_root=str(data["source_root"]),
            files=[FileEntry(str(f["dest"]), str(f["source"]), str(f["source_blob"]), str(f["dest_sha256"]))
                   for f in data.get("file", [])],
            dirs=list(data.get("dir", [])),
            owned=list(data.get("owned", [])),
            test_exclude=list(data.get("test_exclude", [])),
        )
    except (KeyError, TypeError) as exc:
        raise DriftError(f"{path}: malformed entry ({exc})") from exc


def _toml_str(value: str) -> str:
    escaped = value.replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped}"'


def _toml_value(value: Any) -> str:
    if isinstance(value, str):
        return _toml_str(value)
    if isinstance(value, list):
        return "[" + ", ".join(_toml_value(v) for v in value) + "]"
    if isinstance(value, dict):
        return "{ " + ", ".join(f"{k} = {_toml_value(v)}" for k, v in value.items()) + " }"
    raise DriftError(f"cannot write {value!r} to {MANIFEST}")


def _table(name: str, row: dict[str, Any]) -> list[str]:
    lines = [f"[[{name}]]"]
    for key, value in row.items():
        if isinstance(value, list) and value and isinstance(value[0], dict):
            lines.append(f"{key} = [")
            lines.extend(f"  {_toml_value(v)}," for v in value)
            lines.append("]")
        else:
            lines.append(f"{key} = {_toml_value(value)}")
    return [*lines, ""]


def dump_manifest(manifest: Manifest) -> str:
    lines = [
        "# Weland's record of the code-harness files it copies (ticket 0094).",
        "# [[file]] entries are written by tools/drift.py import and record;",
        "# [[dir]], [[owned]] and [[test_exclude]] are edited by hand.",
        "",
        f"source_root = {_toml_str(manifest.source_root)}",
        "",
    ]
    for row in manifest.dirs:
        lines += _table("dir", row)
    for row in sorted(manifest.owned, key=lambda r: str(r.get("path"))):
        lines += _table("owned", row)
    for row in sorted(manifest.test_exclude, key=lambda r: str(r.get("path"))):
        lines += _table("test_exclude", row)
    for entry in sorted(manifest.files, key=lambda f: f.dest):
        lines += _table("file", {
            "dest": entry.dest, "source": entry.source,
            "source_blob": entry.source_blob, "dest_sha256": entry.dest_sha256,
        })
    return "\n".join(lines).rstrip("\n") + "\n"


# --------------------------------------------------------------------------- patches


def make_patch(source: str, dest: str, old: bytes, new: bytes) -> str:
    """FR-8: unified diff, n=3, ``a/<source>`` → ``b/<dest>``, no dates."""
    if old == new:
        return ""
    a = old.decode("utf-8", errors="surrogateescape").splitlines(keepends=True)
    b = new.decode("utf-8", errors="surrogateescape").splitlines(keepends=True)
    out: list[str] = []
    for line in difflib.unified_diff(a, b, fromfile=f"a/{source}", tofile=f"b/{dest}", n=3):
        if line.endswith("\n"):
            out.append(line)
        else:
            out.append(line + "\n\\ No newline at end of file\n")
    return "".join(out)


def inside(plugin: Path, rel: str) -> Path:
    """``plugin / rel``, refused unless it stays inside the plugin directory."""
    root = plugin.resolve()
    path = (root / rel).resolve()
    if path == root or root not in path.parents:
        raise DriftError(f"{rel}: lies outside the plugin directory {root}")
    return path


def patch_path(plugin: Path, dest: str) -> Path:
    return inside(plugin, f"{PATCHES}/{dest}.patch")


def read_patch(plugin: Path, dest: str) -> str:
    """The recorded patch for ``dest``; an absent file is the empty patch."""
    path = patch_path(plugin, dest)
    # Bytes, not read_text: universal newlines would turn a CRLF line in the
    # patch into LF, and it would never again equal the patch make_patch builds.
    return path.read_bytes().decode("utf-8", errors="surrogateescape") if path.is_file() else ""


def write_patch(plugin: Path, dest: str, text: str) -> None:
    path = patch_path(plugin, dest)
    if not text:
        path.unlink(missing_ok=True)
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", errors="surrogateescape", newline="")


# --------------------------------------------------------------------------- context


@dataclass(frozen=True)
class Context:
    plugin: Path
    top: Path

    @property
    def plugin_rel(self) -> str:
        return self.plugin.relative_to(self.top).as_posix()

    def source_path(self, manifest: Manifest, source: str) -> str:
        return (PurePosixPath(manifest.source_root) / source).as_posix()


def context(plugin: Path) -> Context:
    try:
        result = git(plugin, "rev-parse", "--show-toplevel", check=False)
    except DriftError as exc:
        raise DriftError(f"not inside the source repository: {exc}") from exc
    if result.returncode != 0:
        raise DriftError("not inside the source repository (no git work tree)")
    top = Path(result.stdout.decode().strip()).resolve()
    return Context(plugin.resolve(), top)


def require_source(ctx: Context, manifest: Manifest) -> None:
    if head_blob(ctx.top, manifest.source_root) is None:
        raise DriftError(f"not inside the source repository ({manifest.source_root}/ absent at HEAD)")


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


# --------------------------------------------------------------------------- check


def check(plugin: Path) -> tuple[list[str], bool]:
    """Every drift line, sorted, and whether any baseline was unresolvable."""
    manifest = load_manifest(plugin)
    ctx = context(plugin)
    require_source(ctx, manifest)
    lines: list[str] = []
    unresolvable = False
    for entry in manifest.files:
        source = ctx.source_path(manifest, entry.source)
        current = head_blob(ctx.top, source)
        if current is None:
            lines.append(f"SOURCE_MISSING {entry.dest}")
        elif current != entry.source_blob:
            lines.append(f"SOURCE_CHANGED {entry.dest}")
        baseline = blob_bytes(ctx.top, entry.source_blob)
        if baseline is None:
            lines.append(f"BASELINE_UNRESOLVABLE {entry.dest}")
            unresolvable = True
        copy = inside(plugin, entry.dest)
        if not copy.is_file():
            lines.append(f"MISSING {entry.dest}")
            continue
        if sha256(copy) != entry.dest_sha256:
            lines.append(f"LOCAL_EDIT {entry.dest}")
        if baseline is not None:
            expected = make_patch(entry.source, entry.dest, baseline, copy.read_bytes())
            if read_patch(plugin, entry.dest) != expected:
                lines.append(f"PATCH_STALE {entry.dest}")
    lines += _source_added(ctx, manifest)
    lines += _unrecorded(ctx, manifest)
    return sorted(set(lines)), unresolvable


def _source_added(ctx: Context, manifest: Manifest) -> list[str]:
    recorded = {f.source for f in manifest.files}
    out: list[str] = []
    for row in manifest.dirs:
        source_dir = str(row["source"]).rstrip("/")
        excluded = {str(e["path"]) for e in row.get("exclude", [])}
        listing = git(ctx.top, "ls-tree", "-r", "--name-only", "HEAD", "--",
                      ctx.source_path(manifest, source_dir) + "/").stdout.decode().splitlines()
        prefix = manifest.source_root.rstrip("/") + "/"
        for full in listing:
            source = full.removeprefix(prefix)
            if source not in recorded and source not in excluded:
                out.append(f"SOURCE_ADDED {source}")
    return out


def _destination_dirs(manifest: Manifest) -> set[str]:
    dirs = {str(row["dest"]).rstrip("/") for row in manifest.dirs}
    dirs |= {str(PurePosixPath(f.dest).parent) for f in manifest.files}
    return {d for d in dirs if d not in ("", ".")}


def _unrecorded(ctx: Context, manifest: Manifest) -> list[str]:
    known = {f.dest for f in manifest.files} | {str(r["path"]) for r in manifest.owned}
    out: list[str] = []
    for directory in sorted(_destination_dirs(manifest)):
        listed = git(
            ctx.top, "ls-files", "--cached", "--others", "--exclude-standard", "--",
            f"{ctx.plugin_rel}/{directory}/",
        ).stdout.decode().splitlines()
        for full in listed:
            dest = full.removeprefix(ctx.plugin_rel + "/")
            # --cached still lists files deleted from the work tree; skip them.
            if dest not in known and (ctx.plugin / dest).exists():
                out.append(f"UNRECORDED {dest}")
    return out


# --------------------------------------------------------------------------- import, record


def import_files(plugin: Path, specs: Sequence[str]) -> list[str]:
    manifest = load_manifest(plugin)
    ctx = context(plugin)
    require_source(ctx, manifest)
    entries = manifest.by_dest()
    done: list[str] = []
    for spec in specs:
        source, _, dest = spec.partition("=")
        dest = dest or source
        full = ctx.source_path(manifest, source)
        blob = head_blob(ctx.top, full)
        if blob is None:
            raise DriftError(f"{full}: not tracked at HEAD")
        content = blob_bytes(ctx.top, blob)
        if content is None:  # pragma: no cover - the blob was just resolved
            raise DriftError(f"{full}: blob {blob} unreadable")
        target = inside(plugin, dest)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content)
        if blob_mode(ctx.top, full) == "100755":
            target.chmod(0o755)
        entries[dest] = FileEntry(dest, source, blob, hashlib.sha256(content).hexdigest())
        # A recorded patch is kept: the fresh copy no longer carries it, so
        # `check` reports PATCH_STALE until it is re-applied and recorded.
        done.append(dest)
    manifest.files = list(entries.values())
    (plugin / MANIFEST).write_text(dump_manifest(manifest), encoding="utf-8")
    return done


def record(plugin: Path, dests: Iterable[str]) -> list[str]:
    manifest = load_manifest(plugin)
    ctx = context(plugin)
    require_source(ctx, manifest)
    entries = manifest.by_dest()
    done: list[str] = []
    for dest in dests:
        entry = entries.get(dest)
        if entry is None:
            raise DriftError(f"{dest}: no [[file]] entry; import it first")
        full = ctx.source_path(manifest, entry.source)
        blob = head_blob(ctx.top, full)
        content = blob_bytes(ctx.top, blob) if blob else None
        if blob is None or content is None:
            raise DriftError(f"{full}: not tracked at HEAD")
        copy = inside(plugin, dest)
        if not copy.is_file():
            raise DriftError(f"{dest}: copy missing")
        entry.source_blob = blob
        entry.dest_sha256 = sha256(copy)
        write_patch(plugin, dest, make_patch(entry.source, dest, content, copy.read_bytes()))
        done.append(dest)
    (plugin / MANIFEST).write_text(dump_manifest(manifest), encoding="utf-8")
    return done


# --------------------------------------------------------------------------- CLI

USAGE = "usage: drift.py check | import <source[=dest]>... | record <dest>..."


def main(argv: Sequence[str] | None = None, plugin: Path = PLUGIN) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    try:
        if args == ["check"]:
            lines, unresolvable = check(plugin)
            for line in lines:
                print(line)
            return 3 if unresolvable else (1 if lines else 0)
        if len(args) >= 2 and args[0] == "import":
            for dest in import_files(plugin, args[1:]):
                print(f"imported {dest}")
            return 0
        if len(args) >= 2 and args[0] == "record":
            for dest in record(plugin, args[1:]):
                print(f"recorded {dest}")
            return 0
    except DriftError as exc:
        print(f"drift: {exc}", file=sys.stderr)
        return 2
    print(USAGE, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
