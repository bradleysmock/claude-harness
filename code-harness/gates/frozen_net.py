"""The frozen-net gate and its delivery check (ticket 0093).

test-harness freezes a characterization net with ``scripts/freeze-net.sh``:
``<project>/.test-harness/frozen-net.txt`` lists each net file's absolute path
and sha256 (format ``frozen-net/1``, test-harness ``docs/ARTIFACTS.md``). A
build must never change a frozen file, so:

- :func:`run_frozen_net_gate` runs in every directory-mode suite, right after
  secrets. In the main checkout the working manifest is trusted; in a linked
  worktree only the manifest committed at the branch's merge base with the
  base branch is (:mod:`lib.test_harness_paths`). Each failure is attributed
  to the branch (CHANGED, MISSING, MANIFEST_CHANGED) or to a base that moved
  after the branch point (STALE_BASE). It returns None, adding no result,
  when no manifest applies.
- :func:`check_delivery` refuses a squash whose branch changes a manifest or
  a listed net file committed at the merge base or at the commit it lands on.

The policy pauses for the lead on any failure (``gates/policy.py``); nothing
repairs a frozen net.
"""

from __future__ import annotations

import hashlib
import os
import re
import subprocess
import time
from pathlib import Path

from gates import _baseline
from lib import test_harness_paths as thp
from lib import trusted_root
from lib.models import GateError, GateResult

GATE = "frozen-net"
CHANGED = "FROZEN_NET_CHANGED"
MISSING = "FROZEN_NET_MISSING"
MANIFEST_CHANGED = "FROZEN_NET_MANIFEST_CHANGED"
STALE_BASE = "FROZEN_NET_STALE_BASE"
TOOL_ERROR = "TOOL_ERROR"

#: What the lead does for each code; printed by the policy pause halt (FR-11).
REMEDIES: dict[str, str] = {
    CHANGED: "The branch changed a frozen net file. Restore it from the base branch "
             "(git checkout <base> -- <file>); change a net only by re-freezing it on main.",
    MISSING: "The branch deleted or moved a frozen net file. Restore it from the base branch "
             "(git checkout <base> -- <file>).",
    MANIFEST_CHANGED: "The branch changed .test-harness/frozen-net.txt. Restore it from the base "
                      "branch; the net is frozen or re-frozen only on main.",
    STALE_BASE: "The net was frozen or changed on main after this branch started. Commit the "
                "net on main, then rebase the branch onto main and re-run the gate.",
    TOOL_ERROR: "The frozen net could not be checked. Fix the manifest or the repository "
                "state named in the message, then re-run the gate.",
}

_FORMAT_LINE = re.compile(r"#\s*format:\s*(\S+)\s*$")
_SHA256 = re.compile(r"[0-9a-f]{64}")
_CHUNK = 1 << 16
_ABSENT = thp.ABSENT


class ManifestError(ValueError):
    """A manifest the gate cannot read: malformed, out of its project, or of another version."""


def parse_manifest(text: str, project: Path) -> list[tuple[Path, str]]:
    """``(resolved path, sha256)`` per entry; every path must lie under ``project`` (FR-4, FR-7)."""
    root = Path(os.path.realpath(project))
    entries: list[tuple[Path, str]] = []
    seen: set[Path] = set()
    for number, line in enumerate(text.splitlines(), start=1):
        if not line.strip():
            continue
        if line.startswith("#"):
            version = _FORMAT_LINE.match(line)
            if version and version.group(1) != "frozen-net/1":
                raise ManifestError(f"unknown manifest format {version.group(1)!r} (expected frozen-net/1)")
            continue
        raw, tab, digest = line.partition("\t")
        if not tab or not raw or not _SHA256.fullmatch(digest) or not os.path.isabs(raw):
            raise ManifestError(f"line {number}: expected '<absolute path><TAB><sha256>'")
        path = Path(os.path.realpath(raw))
        if path == root or root not in path.parents:
            raise ManifestError(f"line {number}: {raw} lies outside the project directory {root}")
        if path in seen:
            raise ManifestError(f"line {number}: {raw} is listed twice")
        seen.add(path)
        entries.append((path, digest))
    return entries


class UnreadableError(Exception):
    """A net file or manifest exists but cannot be read (e.g. no permission)."""


def _denied(path: Path, exc: PermissionError) -> UnreadableError:
    return UnreadableError(f"{path}: {exc.strerror}")


def file_sha256(path: Path) -> str | None:
    """The file's sha256, read in chunks, or None when it is absent."""
    digest = hashlib.sha256()
    try:
        with path.open("rb") as handle:
            for chunk in iter(lambda: handle.read(_CHUNK), b""):
                digest.update(chunk)
    except _ABSENT:
        return None
    except PermissionError as exc:
        raise _denied(path, exc) from exc
    return digest.hexdigest()


def _read(path: Path) -> bytes | None:
    try:
        return path.read_bytes()
    except _ABSENT:
        return None
    except PermissionError as exc:
        raise _denied(path, exc) from exc


def _is_file(path: Path) -> bool:
    """:func:`thp.is_regular_file`, with a permission failure as :class:`UnreadableError`."""
    try:
        return thp.is_regular_file(path)
    except PermissionError as exc:
        raise _denied(path, exc) from exc


def _exists(path: Path) -> bool:
    try:
        path.stat()
    except _ABSENT:
        return False
    except PermissionError as exc:
        raise _denied(path, exc) from exc
    return True


def _unreadable(exc: UnreadableError) -> GateError:
    return _error(TOOL_ERROR, f"frozen net could not be read: {exc}")


def _error(code: str, message: str, file: Path | str | None = None) -> GateError:
    return GateError(message=message, file=None if file is None else str(file), line=None,
                     column=None, code=code, severity="error")


def _result(errors: list[GateError], started: float) -> GateResult:
    return GateResult(gate=GATE, passed=not errors, errors=errors,
                      duration_ms=int((time.monotonic() - started) * 1000))


# --------------------------------------------------------------------------- gate


def _check_main(project: Path) -> list[GateError]:
    """Main checkout (FR-6): the working manifest is trusted."""
    manifest = project / thp.MANIFEST_REL
    try:
        entries = parse_manifest(manifest.read_text(encoding="utf-8"), project)
    except (OSError, UnicodeDecodeError, ManifestError) as exc:
        return [_error(TOOL_ERROR, f"frozen-net manifest {manifest} is unreadable: {exc}", manifest)]
    errors = []
    for path, recorded in entries:
        try:
            actual = file_sha256(path)
        except UnreadableError as exc:
            errors.append(_unreadable(exc))
            continue
        if actual is None:
            errors.append(_error(MISSING, f"frozen net file {path} is missing; restore it.", path))
        elif actual != recorded:
            errors.append(_error(CHANGED, f"frozen net file {path} was changed; restore it.", path))
    return errors


def _check_worktree(layout: thp.Layout, project: Path, base: str) -> list[GateError]:
    """Linked worktree (FR-3..FR-5): the manifest at the merge base is trusted."""
    main_manifest = project / thp.MANIFEST_REL
    rel = thp.repo_path(layout, main_manifest)
    trusted = thp.read_blob(layout.main, base, rel)
    here = layout.in_gated(project)
    branch_manifest = here / thp.MANIFEST_REL
    work = _read(branch_manifest)
    on_main = _read(main_manifest)
    errors: list[GateError] = []
    if work != trusted:
        what = "added" if trusted is None else ("deleted" if work is None else "edited")
        errors.append(_error(
            MANIFEST_CHANGED,
            f"the branch {what} {branch_manifest}; restore it from the base branch.",
            branch_manifest))
    if on_main is not None and on_main != trusted:
        errors.append(_error(
            STALE_BASE,
            f"the main checkout's {main_manifest} differs from the one at this branch's "
            "base: the net was frozen or changed on main after the branch point. Commit it on main "
            "and rebase onto it.", main_manifest))
    if trusted is None:
        return errors
    try:
        entries = parse_manifest(trusted.decode("utf-8"), project)
    except (UnicodeDecodeError, ManifestError) as exc:
        return errors + [_error(TOOL_ERROR, f"frozen-net manifest {rel} at {base[:12]} is unreadable: {exc}")]
    for path, recorded in entries:
        target = here / path.relative_to(project)
        try:
            actual = file_sha256(target)
        except UnreadableError as exc:
            errors.append(_unreadable(exc))
            continue
        if actual == recorded:
            continue
        at_base = thp.read_blob(layout.main, base, thp.repo_path(layout, path))
        if at_base is not None and hashlib.sha256(at_base).hexdigest() == recorded:
            if actual is None:
                errors.append(_error(MISSING, f"the branch deleted or moved frozen net file {target}; "
                                              "restore it.", target))
            else:
                errors.append(_error(CHANGED, f"the branch changed frozen net file {target}; "
                                              "restore it.", target))
        else:
            errors.append(_error(
                STALE_BASE,
                f"frozen net file {target} does not match the manifest at this branch's base, and "
                "the base does not hold the recorded content: the net was frozen or changed on main "
                "after the branch point. Commit it on main and rebase onto it.", target))
    return errors


def _run_trust() -> trusted_root.Trust | None:
    """The trust the server published for this run (ticket 0098), if any."""
    return _baseline.TRUST.get()


def run_frozen_net_gate(directory: str | Path) -> GateResult | None:
    """The gate result for ``directory``, or None when no manifest applies (FR-1)."""
    started = time.monotonic()
    try:
        layout = thp.resolve(directory, _run_trust())
    except thp.LayoutError as exc:
        # Inside git, a directory the trusted repository does not list is a
        # TOOL_ERROR whenever a net could apply: one is near, M's base tracks a
        # manifest, or (with no trusted M) the checkout's own base does (ticket
        # 0104, FR-4). Outside git, only a near manifest counts.
        if thp.manifest_near(directory, exc.top) or (exc.top is not None and (
                thp.base_tracks_manifest(exc.main) if exc.main is not None
                else thp.own_base_tracks_manifest(exc.top))):
            return _result([_error(TOOL_ERROR, f"frozen-net layout could not be resolved: {exc}")], started)
        return None
    errors: list[GateError] = []
    applied = False
    base: str | None = None
    for project in layout.candidates:
        if not layout.in_worktree:
            try:
                if _is_file(project / thp.MANIFEST_REL):
                    applied = True
                    errors += _check_main(project)
            except UnreadableError as exc:
                applied = True
                errors.append(_unreadable(exc))
            continue
        try:
            visible = _exists(layout.in_gated(project) / thp.MANIFEST_REL) or _exists(project / thp.MANIFEST_REL)
        except UnreadableError as exc:
            applied = True
            errors.append(_unreadable(exc))
            continue
        try:
            if base is None:
                base = thp.base_commit(layout)
        except thp.LayoutError as exc:
            if visible:
                return _result([_error(TOOL_ERROR, f"frozen-net base could not be read: {exc}")], started)
            # Without a base there is no trusted manifest to find; only a visible one applies.
            continue
        try:
            if not visible and thp.read_blob(layout.main, base, thp.repo_path(layout, project / thp.MANIFEST_REL)) is None:
                continue
            applied = True
            errors += _check_worktree(layout, project, base)
        except UnreadableError as exc:
            applied = True
            errors.append(_unreadable(exc))
        except thp.LayoutError as exc:
            # Once a manifest may apply, a failed blob read never passes (FR-3).
            applied = True
            errors.append(_error(TOOL_ERROR, f"frozen-net blob could not be read: {exc}"))
    return _result(errors, started) if applied else None


# --------------------------------------------------------------------------- delivery


def _git(top: Path, *args: str) -> bytes:
    result = subprocess.run(["git", "-C", str(top), *args], capture_output=True, check=False)
    if result.returncode != 0:
        raise thp.LayoutError(f"git {' '.join(args)} failed: {result.stderr.decode('utf-8', 'replace').strip()}")
    return result.stdout


def _names(output: bytes) -> list[str]:
    return [name.decode("utf-8", "surrogateescape") for name in output.split(b"\0") if name]


def check_delivery(repo: Path, tip: str) -> list[GateError]:
    """Errors when squashing commit ``tip`` onto ``repo``'s ``HEAD`` would change a frozen net (FR-12).

    Path-level only: a change is any path the branch's diff from its merge base
    with ``HEAD`` names (``--no-renames``, so a rename names both paths)."""
    try:
        top = Path(_git(repo, "rev-parse", "--show-toplevel").decode().strip())
        head = _git(top, "rev-parse", "--verify", "HEAD^{commit}").decode().strip()
        base = _git(top, "merge-base", tip, head).decode().strip()
        changed = set(_names(_git(top, "diff", "--name-only", "-z", "--no-renames", base, tip)))
    except (thp.LayoutError, OSError) as exc:
        return [_error(TOOL_ERROR, f"frozen-net delivery check failed: {exc}")]
    errors: dict[tuple[str, str], GateError] = {}
    for commit in dict.fromkeys((base, head)):
        try:
            tracked = _names(_git(top, "ls-tree", "-r", "-z", "--name-only", commit))
        except (thp.LayoutError, OSError) as exc:
            return [_error(TOOL_ERROR, f"frozen-net delivery check failed: {exc}")]
        for manifest in (name for name in tracked if thp.is_manifest_path(name)):
            if manifest in changed:
                errors.setdefault((MANIFEST_CHANGED, manifest), _error(
                    MANIFEST_CHANGED, f"the branch changes {manifest}; restore it before delivering.", manifest))
            prefix = manifest[: -len(thp.MANIFEST_REL)].rstrip("/")
            project = top / prefix
            try:
                # The raw blob, not --filters: this check compares paths only,
                # and a filter is unversioned config that could rewrite it.
                text = _git(top, "cat-file", "blob", f"{commit}:{manifest}").decode("utf-8")
                entries = parse_manifest(text, project)
            except (thp.LayoutError, OSError, UnicodeDecodeError, ManifestError) as exc:
                return [_error(TOOL_ERROR, f"frozen-net manifest {manifest} at {commit[:12]} is unreadable: {exc}")]
            root = Path(os.path.realpath(project))
            for path, _digest in entries:
                name = (Path(prefix) / path.relative_to(root)).as_posix()
                if name in changed:
                    errors.setdefault((CHANGED, name), _error(
                        CHANGED, f"the branch changes frozen net file {name}; restore it before delivering.", name))
    return list(errors.values())
