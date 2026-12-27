#!/usr/bin/env python3
"""The frozen-net manifest: test-harness's one parser and writer (ticket 0106).

``.test-harness/frozen-net.txt`` is ``frozen-net/1``: an optional
``# format: frozen-net/1`` line, other ``#`` comments, and one
``<absolute path><TAB><sha256>`` line per frozen file. :func:`parse` follows
the same rules as code-harness's ``gates/frozen_net.parse_manifest`` (the two
plugins stay independent, so each keeps its own copy, tested on the same cases).

Used by ``net_guard.py``, ``validate_artifact.py`` and, as a command line, by
``freeze-net.sh``, ``unfreeze-net.sh`` and ``verify-net.sh``::

    frozen_net_manifest.py freeze <root> <manifest> <file>...
    frozen_net_manifest.py remove <manifest> <file>...
    frozen_net_manifest.py verify <base ref>

Exit codes: 0 done, 1 refused or verification failed, 3 bad input.
None of this is a boundary against an agent with a shell: review of the
branch diff remains the control.
"""
from __future__ import annotations

import hashlib
import os
import re
import subprocess
import sys
import tempfile
from collections.abc import Iterable
from datetime import datetime, timezone
from pathlib import Path
from typing import NamedTuple

FORMAT = "frozen-net/1"
MANIFEST_REL = ".test-harness/frozen-net.txt"
FORMAT_LINE = re.compile(r"#\s*format:\s*(\S+)\s*$")
SHA256 = re.compile(r"[0-9a-f]{64}")
GIT_TIMEOUT = 60
_CHUNK = 1 << 20


class ManifestError(ValueError):
    """The manifest cannot be read as ``frozen-net/1``."""


class Line(NamedTuple):
    """One entry as written: its line number, raw path and sha256."""

    number: int
    path: str
    sha256: str


class Scan(NamedTuple):
    """A manifest read line by line, without touching the filesystem."""

    entries: list[Line]
    #: ``(line number, problem)`` for every line that breaks the format.
    problems: list[tuple[int, str]]
    #: The declared format, or None when there is no format line.
    declared: str | None
    #: The line number of the (first) format line; 0 without one.
    declared_at: int = 0


def scan(text: str) -> Scan:
    """The entries and format problems of ``text`` (syntax only)."""
    entries: list[Line] = []
    problems: list[tuple[int, str]] = []
    declared: str | None = None
    declared_at = 0
    seen: set[str] = set()
    for number, line in enumerate(text.splitlines(), start=1):
        if not line.strip():
            continue
        if line.startswith("#"):
            version = FORMAT_LINE.match(line)
            if version is not None:
                if declared is None:
                    declared, declared_at = version.group(1), number
                elif version.group(1) != declared:
                    # A repeated identical line is accepted, as code-harness's parser does.
                    problems.append((number, f"a second, different format line ({version.group(1)})"))
            continue
        raw, tab, digest = line.partition("\t")
        if not tab or not raw or not SHA256.fullmatch(digest) or not os.path.isabs(raw):
            problems.append((number, "entry must be <absolute path><TAB><64 lowercase hex sha256>"))
            continue
        if raw in seen:
            problems.append((number, f"duplicate path {raw}"))
        seen.add(raw)
        entries.append(Line(number, raw, digest))
    return Scan(entries, problems, declared, declared_at)


def parse(text: str, project: Path) -> list[tuple[Path, str]]:
    """``(resolved path, sha256)`` per entry; every path must lie under
    ``project``. Raises :class:`ManifestError` on any problem."""
    found = scan(text)
    if found.declared is not None and found.declared != FORMAT:
        raise ManifestError(f"unknown manifest format {found.declared!r} (expected {FORMAT})")
    if found.problems:
        number, problem = found.problems[0]
        raise ManifestError(f"line {number}: {problem}")
    root = Path(os.path.realpath(project))
    entries: list[tuple[Path, str]] = []
    seen: set[Path] = set()
    for line in found.entries:
        path = Path(os.path.realpath(line.path))
        if path == root or root not in path.parents:
            raise ManifestError(f"line {line.number}: {line.path} lies outside the project directory {root}")
        if path in seen:
            raise ManifestError(f"line {line.number}: {line.path} is listed twice")
        seen.add(path)
        entries.append((path, line.sha256))
    return entries


def read(manifest: Path) -> list[tuple[Path, str]]:
    """:func:`parse` of ``manifest``, whose project is the directory holding
    ``.test-harness/``. An unreadable file is a :class:`ManifestError`."""
    try:
        text = manifest.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise ManifestError(f"{manifest}: cannot be read: {exc}") from exc
    return parse(text, manifest.parent.parent)


def render(entries: Iterable[tuple[Path | str, str]]) -> str:
    """A manifest holding ``entries``, in the order given."""
    lines = [
        f"# format: {FORMAT}",
        f"# frozen characterization net, updated {datetime.now(timezone.utc):%Y-%m-%dT%H:%M:%SZ}",
        "# path<TAB>sha256: net-guard.sh blocks edits to these files; commit this file",
    ]
    lines += [f"{path}\t{digest}" for path, digest in entries]
    return "\n".join(lines) + "\n"


def write(manifest: Path, entries: Iterable[tuple[Path | str, str]]) -> None:
    """Replace ``manifest`` atomically."""
    manifest.parent.mkdir(parents=True, exist_ok=True)
    fd, temp = tempfile.mkstemp(dir=manifest.parent, prefix=".frozen-net.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(render(entries))
        os.replace(temp, manifest)
    except BaseException:
        Path(temp).unlink(missing_ok=True)
        raise


def sha256_of(path: Path) -> str | None:
    """The file's sha256, or None when it is absent."""
    digest = hashlib.sha256()
    try:
        with path.open("rb") as handle:
            for chunk in iter(lambda: handle.read(_CHUNK), b""):
                digest.update(chunk)
    except (FileNotFoundError, NotADirectoryError, IsADirectoryError):
        return None
    return digest.hexdigest()


# ── freeze and remove ────────────────────────────────────────────────────────

class Refused(Exception):
    """The request is refused (exit 1)."""


def _existing(manifest: Path) -> list[tuple[Path, str]]:
    return read(manifest) if manifest.exists() else []


def _has_control(text: str) -> bool:
    return any(c in text for c in "\t\n\r")


def freeze(root: Path, manifest: Path, files: list[str]) -> list[Path]:
    """Add ``files`` to ``manifest``, keeping every entry already there.
    Refuses a file outside ``root``, a path with a tab or newline, and a file
    whose recorded hash would change. Returns the files newly added."""
    root = Path(os.path.realpath(root))
    entries = _existing(manifest)
    recorded = dict(entries)
    added: list[Path] = []
    for name in files:
        path = Path(os.path.realpath(name))
        if _has_control(name) or _has_control(str(path)):
            raise Refused(f"{name!r}: a path with a tab or newline cannot be frozen")
        if path == root or root not in path.parents:
            raise Refused(f"{name}: lies outside the project root {root}")
        digest = sha256_of(path) if path.is_file() else None
        if digest is None:
            raise Refused(f"{name}: is not a file")
        if path in recorded:
            if recorded[path] != digest:
                raise Refused(
                    f"{path} is already frozen with another hash; a frozen file cannot be "
                    "re-frozen (unfreeze it on the base branch first)")
            continue
        recorded[path] = digest
        entries.append((path, digest))
        added.append(path)
    write(manifest, entries)
    return added


def remove(manifest: Path, files: list[str]) -> list[Path]:
    """Drop ``files`` from ``manifest``; refuses a file it does not list."""
    entries = _existing(manifest)
    listed = {path for path, _ in entries}
    gone = [Path(os.path.realpath(name)) for name in files]
    for name, path in zip(files, gone):
        if path not in listed:
            raise Refused(f"{name}: is not in {manifest}")
    write(manifest, [(path, digest) for path, digest in entries if path not in gone])
    return gone


# ── verification ─────────────────────────────────────────────────────────────

def _git(cwd: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True,
                          check=False, timeout=GIT_TIMEOUT)


class Layout(NamedTuple):
    """Where a checkout is and which checkout owns the manifests' paths."""

    top: Path
    #: The main checkout's top level (== top outside a linked worktree).
    main: Path


def layout(cwd: Path) -> Layout | None:
    """The checkout holding ``cwd``, or None outside git."""
    top = _git(cwd, "rev-parse", "--show-toplevel")
    common = _git(cwd, "rev-parse", "--path-format=absolute", "--git-common-dir")
    if top.returncode != 0 or common.returncode != 0:
        return None
    top_path = Path(os.path.realpath(top.stdout.strip()))
    common_path = Path(os.path.realpath(common.stdout.strip()))
    main = common_path.parent if common_path.name == ".git" else top_path
    return Layout(top_path, main)


def remap(path: Path, here: Layout) -> Path:
    """``path``, written against the main checkout, in ``here``'s checkout."""
    if here.main == here.top:
        return path
    try:
        return here.top / path.relative_to(here.main)
    except ValueError:
        return path


class VerifyError(Exception):
    """The base ref cannot be used (exit 3)."""


def verify(cwd: Path, base_ref: str) -> list[str]:
    """Problems with the frozen nets of ``cwd``'s checkout: a listed file
    missing or changed, or a manifest that differs from its copy at
    ``merge-base(base_ref, HEAD)``. Empty when everything holds."""
    here = layout(cwd)
    if here is None:
        raise VerifyError(f"{cwd} is not in a git checkout")
    if _git(here.top, "rev-parse", "--verify", "--quiet", f"{base_ref}^{{commit}}").returncode != 0:
        raise VerifyError(f"base ref {base_ref!r} does not resolve to a commit")
    merge_base = _git(here.top, "merge-base", base_ref, "HEAD")
    if merge_base.returncode != 0:
        raise VerifyError(f"{base_ref!r} and HEAD share no history")
    base = merge_base.stdout.strip()
    short = base[:12]
    anchored = _manifest_paths(here.top, base)
    working = _working_manifests(here.top)
    # Only a repository with no manifest in history or in the working tree has
    # nothing to verify; an uncommitted manifest has no anchor and fails below.
    if not anchored and not working and not _ever_committed(here.top):
        print("verify-net: no frozen net in history; nothing to verify")
        return []
    problems: list[str] = []
    for rel in sorted(anchored | working):
        anchor = _show(here.top, base, rel)
        current_path = here.top / rel
        current = current_path.read_text(encoding="utf-8") if current_path.is_file() else None
        if anchor is None:
            problems.append(f"{rel}: absent at merge base {short}; it must be committed on the base branch")
            continue
        if current != anchor:
            problems.append(f"{rel}: not identical to its copy at merge base {short}")
        project = here.main / Path(rel).parent.parent
        try:
            entries = parse(anchor, project)
        except ManifestError as exc:
            problems.append(f"{rel} at {short}: {exc}")
            continue
        for path, digest in entries:
            target = remap(path, here)
            actual = sha256_of(target)
            if actual is None:
                problems.append(f"{target}: a frozen file is missing")
            elif actual != digest:
                problems.append(f"{target}: a frozen file has changed")
    return problems


def _manifest_paths(top: Path, commit: str) -> set[str]:
    listing = _git(top, "ls-tree", "-r", "-z", "--name-only", commit)
    if listing.returncode != 0:
        raise VerifyError(f"cannot list {commit}: {listing.stderr.strip()}")
    return {n for n in listing.stdout.split("\0") if n == MANIFEST_REL or n.endswith("/" + MANIFEST_REL)}


def _working_manifests(top: Path) -> set[str]:
    """Manifests in the working tree, tracked or not, but not ignored ones
    (nor those of nested repositories such as worktrees under the checkout)."""
    listing = _git(top, "ls-files", "-z", "--cached", "--others", "--exclude-standard",
                   "--", f":(glob)**/{MANIFEST_REL}")
    if listing.returncode != 0:
        raise VerifyError(f"cannot list the working tree: {listing.stderr.strip()}")
    return {n for n in listing.stdout.split("\0") if n and (top / n).is_file()}


def _ever_committed(top: Path) -> bool:
    found = _git(top, "log", "--all", "-1", "--format=%H", "--", f":(glob)**/{MANIFEST_REL}")
    return bool(found.stdout.strip())


def _show(top: Path, commit: str, rel: str) -> str | None:
    shown = _git(top, "show", f"{commit}:{rel}")
    return shown.stdout if shown.returncode == 0 else None


# ── command line ─────────────────────────────────────────────────────────────

USAGE = """usage: frozen_net_manifest.py freeze <root> <manifest> <file>...
       frozen_net_manifest.py remove <manifest> <file>...
       frozen_net_manifest.py verify <base ref>"""


def main(argv: list[str]) -> int:
    try:
        if len(argv) >= 4 and argv[0] == "freeze":
            added = freeze(Path(argv[1]), Path(argv[2]), argv[3:])
            print(f"Froze {len(added)} new file(s) into {argv[2]}")
            return 0
        if len(argv) >= 3 and argv[0] == "remove":
            gone = remove(Path(argv[1]), argv[2:])
            print(f"Unfroze {len(gone)} file(s) from {argv[1]}")
            return 0
        if len(argv) == 2 and argv[0] == "verify":
            problems = verify(Path.cwd(), argv[1])
            for problem in problems:
                print(f"verify-net: {problem}", file=sys.stderr)
            return 1 if problems else 0
    except (Refused, ManifestError) as exc:
        print(f"frozen-net: {exc}", file=sys.stderr)
        return 1
    except VerifyError as exc:
        print(f"verify-net: {exc}", file=sys.stderr)
        return 3
    print(USAGE, file=sys.stderr)
    return 3


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
