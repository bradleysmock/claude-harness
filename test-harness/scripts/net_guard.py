#!/usr/bin/env python3
"""PreToolUse guard: deny file-tool edits to a frozen characterization net
(ticket 0106). Run by ``net-guard.sh`` with the hook payload on stdin.

The manifests that apply are every ``.test-harness/frozen-net.txt`` from the
target's directory up to its git top level, plus, in a linked worktree, the
main checkout's counterparts with their entries mapped into the worktree.
A target that is the same file as an entry, or that is itself an existing
manifest, is denied with exit 2. Once any manifest applies, every error is a
denial too (fail closed); with none, the guard allows (exit 0). An error this
module does not expect ends it with a traceback, which ``net-guard.sh`` turns
into a denial when a manifest is near.

This guards Claude Code's file tools only. A shell can still write a frozen
file; ``verify-net.sh`` catches that at the mutation gate.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import NamedTuple

sys.path.insert(0, str(Path(__file__).resolve().parent))
import frozen_net_manifest as fnm  # noqa: E402 - the scripts directory is not a package

ALLOW, DENY = 0, 2
FILE_TOOLS = {"Write", "Edit", "MultiEdit", "NotebookEdit"}
GIT_TIMEOUT = 20


class Denied(Exception):
    """The edit is denied; the message is the reason."""


#: The errors the guard reports as a denial (when a manifest applies).
EXPECTED = (Denied, fnm.ManifestError, OSError, ValueError, subprocess.SubprocessError)


class Manifest(NamedTuple):
    path: Path
    #: The directory holding ``.test-harness/``: the parser's project.
    project: Path
    #: (from, to): entries under ``from`` are mapped under ``to``; None maps nothing.
    mapping: tuple[Path, Path] | None


def _git(cwd: Path, *args: str) -> str | None:
    try:
        done = subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True,
                              check=False, timeout=GIT_TIMEOUT)
    except FileNotFoundError:
        return None  # no git: treat as outside a repository
    return done.stdout.strip() if done.returncode == 0 else None


def _existing_dir(path: Path) -> Path:
    for candidate in (path, *path.parents):
        if candidate.is_dir():
            return candidate
    return Path("/")


def _ancestors(start: Path, top: Path | None) -> list[Path]:
    """``start`` and its parents, up to and including ``top`` (to / outside git)."""
    found: list[Path] = []
    for candidate in (start, *start.parents):
        found.append(candidate)
        if candidate == top:
            break
    return found


def manifests(target: Path) -> list[Manifest]:
    """The manifests that apply to ``target`` (an absolute, resolved path)."""
    start = _existing_dir(target.parent)
    top_text = _git(start, "rev-parse", "--show-toplevel")
    top = Path(os.path.realpath(top_text)) if top_text else None
    dirs = _ancestors(start, top)
    here = [d for d in dirs if (d / fnm.MANIFEST_REL).exists()]
    if top is None:
        return [Manifest(d / fnm.MANIFEST_REL, d, None) for d in here]
    common_text = _git(start, "rev-parse", "--path-format=absolute", "--git-common-dir")
    if common_text is None:
        raise Denied(f"cannot read the git layout of {start}")
    common = Path(os.path.realpath(common_text))
    main = common.parent if common.name == ".git" else top
    if main == top:
        return [Manifest(d / fnm.MANIFEST_REL, d, None) for d in here]
    # A linked worktree: every manifest, the branch's copy and the main
    # checkout's, lists main-checkout paths, so each is parsed against its main
    # counterpart and mapped into the worktree.
    found = [Manifest(d / fnm.MANIFEST_REL, main / d.relative_to(top), (main, top)) for d in here]
    for d in dirs:
        counterpart = main / d.relative_to(top)
        if (counterpart / fnm.MANIFEST_REL).exists():
            found.append(Manifest(counterpart / fnm.MANIFEST_REL, counterpart, (main, top)))
    return found


def _case_insensitive(directory: Path) -> bool:
    """Whether the filesystem holding ``directory`` folds case: the same
    directory with its case swapped resolves to the same inode only there."""
    swapped = Path(str(directory).swapcase())
    if swapped == directory:
        return False
    try:
        return os.path.samefile(directory, swapped)
    except FileNotFoundError:
        return False


def same(a: Path, b: Path) -> bool:
    """Whether ``a`` and ``b`` name one file: the same inode when both exist,
    else the same normalised path (case-insensitively where the filesystem is)."""
    if a.exists() and b.exists():
        return os.path.samefile(a, b)
    if a == b:
        return True
    return str(a).lower() == str(b).lower() and _case_insensitive(_existing_dir(a.parent))


def target_of(payload: object) -> Path | None:
    """The file a file tool would write, resolved; None for any other tool."""
    if not isinstance(payload, dict):
        raise Denied("the hook payload is not a JSON object")
    tool = payload.get("tool_name")
    tool_input = payload.get("tool_input")
    if not isinstance(tool_input, dict):
        if tool in FILE_TOOLS:
            raise Denied(f"{tool} has no tool_input")
        return None
    raw = tool_input.get("file_path") or tool_input.get("notebook_path") or tool_input.get("path")
    if not raw:
        if tool in FILE_TOOLS:
            raise Denied(f"{tool} names no file")
        return None
    if not isinstance(raw, str):
        raise Denied(f"{tool}'s target is not a string")
    path = Path(os.path.expanduser(raw))
    if not path.is_absolute():
        base = payload.get("cwd")
        path = Path(base if isinstance(base, str) and base else os.getcwd()) / path
    return Path(os.path.realpath(path))


def _entries(manifest: Manifest) -> list[Path]:
    """The manifest's files, mapped into the checkout being edited."""
    if manifest.mapping is None:
        return [path for path, _ in fnm.read(manifest.path)]
    try:
        text = manifest.path.read_text(encoding="utf-8")
    except UnicodeDecodeError as exc:
        raise fnm.ManifestError(f"{manifest.path}: cannot be read: {exc}") from exc
    source, dest = manifest.mapping
    return [dest / path.relative_to(source) for path, _ in fnm.parse(text, manifest.project)]


def decide(text: str) -> int:
    """ALLOW, or raise :class:`Denied` with the reason."""
    try:
        payload = json.loads(text)
    except ValueError as exc:
        raise Denied(f"the hook payload is not JSON: {exc}") from exc
    target = target_of(payload)
    if target is None:
        return ALLOW
    found = manifests(target)
    if not found:
        return ALLOW
    if target.name == "frozen-net.txt" and target.parent.name == ".test-harness" and target.exists():
        raise Denied(f"{target} is a frozen-net manifest; only freeze-net.sh and "
                     "unfreeze-net.sh change it")
    for manifest in found:
        for path in _entries(manifest):
            if same(target, path):
                raise Denied(
                    f"{target.name} is part of a FROZEN characterization net "
                    f"({manifest.path}) and is immutable. If behaviour must change, stop and "
                    "escalate to a human; do not edit the net to make a test pass.")
    return ALLOW


def probe(start: Path) -> bool:
    """Whether any manifest could apply near ``start``: decides whether an
    error is a denial. A probe that cannot tell answers True (fail closed)."""
    try:
        return bool(manifests(Path(os.path.realpath(start)) / "probe"))
    except EXPECTED:
        return True


def _start(text: str) -> Path:
    """Where to probe after an error: the target's directory when it can be
    read, else the project directory."""
    try:
        target = target_of(json.loads(text))
    except EXPECTED:
        target = None
    if target is not None:
        return target.parent
    return Path(os.environ.get("CLAUDE_PROJECT_DIR") or os.getcwd())


def main() -> int:
    text = ""
    try:
        text = sys.stdin.read()
        return decide(text)
    except Denied as exc:
        reason = str(exc)
    except EXPECTED as exc:
        reason = f"net-guard could not check the edit: {type(exc).__name__}: {exc}"
    if not probe(_start(text)):
        return ALLOW
    sys.stderr.write(f"BLOCKED by test-harness: {reason}\n")
    return DENY


if __name__ == "__main__":
    raise SystemExit(main())
