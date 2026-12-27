"""Gate stamps: a full gate run's verdict, tied to the exact files it graded (ticket 0099).

``gate_run_on_dir`` digests the graded checkout before and after a run and,
when nothing changed, records the outcome here. The Stop hook and delivery then
check the stamp instead of running a second gate of their own.

- The digest is the git tree id of the checkout's working files (staged,
  unstaged and untracked-not-ignored), minus anything under a ``.tickets/`` or
  ``.harness/`` directory and any ``gate-findings.md``. It is built in a temporary index seeded from a copy
  of the real one, so only changed files are hashed and the real index is never
  touched. Each check writes loose blobs for changed files; ``git gc`` prunes them.
- A stamp lives at ``<git common dir>/harness/gate-stamps/<key>.json``, outside
  every graded tree, keyed by the checkout's top level and the directory's offset.
- The stamp also records a hash of the trusted grading files, so tightening a
  threshold in the main checkout stales every earlier stamp.

- The stamp records the engine version that wrote it (ticket 0104). A stamp
  without one, or older than :data:`MIN_STAMP_ENGINE`, fails :func:`check`.
- Callers that hold a trusted checkout record (the server, delivery, the Stop
  hook) run these functions inside :func:`pinned_for`, so git is pointed at the
  record's git directory and work tree from the main checkout's records and
  never through the checkout's own ``.git`` file (ticket 0104).

A stamp is a plain file: anything with a shell could forge one. It records what
the gate saw; it is not a signature.

Stdlib only, every git call an argument list with a timeout: the Stop hook
loads this standalone.
"""
from __future__ import annotations

import contextlib
import contextvars
import functools
import hashlib
import json
import os
import shutil
import subprocess
import tempfile
import time
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from lib import retired_tests

#: Seconds any one git call may take.
GIT_TIMEOUT = 60
#: Stamps older than this engine version fail :func:`check`. Raise it, in step
#: with ``.claude-plugin/plugin.json``, only when a gate fix must void earlier
#: verdicts; the checker's own version plays no part (ticket 0104, FR-8).
MIN_STAMP_ENGINE = "1.14.0"
#: The plugin manifest whose ``version`` is the engine version a stamp records.
PLUGIN_JSON = Path(__file__).resolve().parents[1] / ".claude-plugin" / "plugin.json"
#: GIT_DIR / GIT_WORK_TREE for the current caller, from a trusted record.
_PINNED: contextvars.ContextVar[dict[str, str] | None] = contextvars.ContextVar(
    "gate_stamp_pinned", default=None)
#: The trusted files whose contents decide a grade, relative to the trusted directory.
GRADING_FILES = (".tickets/_standards.md", ".tickets/_thresholds.yaml", ".harness.toml")
#: Directory names whose contents never count toward the digest.
EXCLUDED_DIRS = (".tickets", ".harness")
#: Gate outputs written into the graded tree; they never count toward the digest.
#: (Beyond solution.md's `.tickets/`/`.harness/`: the secrets, SAST and
#: dependency-audit gates write ``gate-findings.md`` into the graded directory, so
#: a project that does not ignore it could otherwise never be stamped.)
EXCLUDED_FILES = ("gate-findings.md",)
_STAMPS = Path("harness") / "gate-stamps"


class StampError(Exception):
    """git could not digest a checkout."""


@dataclass(frozen=True)
class Verdict:
    """The result of checking one directory's stamp."""

    ok: bool
    #: Empty when ok; otherwise "no stamp", "stale digest", "changed grading
    #: files", "stamped outcome <outcome> (failing: ...)" or a git failure.
    reason: str
    #: The checkout's current digest ("" when it could not be computed).
    digest: str
    #: The stamped digest, None without a readable stamp.
    stamped: str | None


@contextlib.contextmanager
def pinned(git_dir: Path, work_tree: Path) -> Iterator[None]:
    """Run git in this context against ``git_dir`` and ``work_tree`` only."""
    token = _PINNED.set({"GIT_DIR": str(git_dir), "GIT_WORK_TREE": str(work_tree)})
    try:
        yield
    finally:
        _PINNED.reset(token)


def record_env(trust: Any) -> dict[str, str] | None:
    """``GIT_DIR``/``GIT_WORK_TREE`` for ``trust``'s checkout record (a
    ``trusted_root.Trust``), or None with no checkout (outside M). ``trust`` is
    typed ``Any`` and read by attribute because this module stays stdlib-only
    (see the module docstring) and does not import ``lib.trusted_root``.

    The record's git directory is ``<common>/worktrees/<record>``, or the common
    directory itself for the main checkout. A listed checkout with no record
    name, or a directory inside a submodule of it, cannot be pinned."""
    checkout = getattr(trust, "checkout", None)
    common = getattr(trust, "common_dir", None)
    if checkout is None or common is None:
        return None
    directory = getattr(trust, "directory", None)
    if directory is not None and nested_repository(Path(directory), Path(checkout.path)):
        raise StampError(
            f"{directory} is inside a submodule or nested repository of {checkout.path}; "
            "its files cannot be digested through the checkout's record")
    if Path(checkout.path) == getattr(trust, "main", None):
        git_dir = Path(common)
    elif checkout.record:
        git_dir = Path(common) / "worktrees" / checkout.record
    else:
        raise StampError(f"{checkout.path} has no worktree record in {common}")
    return {"GIT_DIR": str(git_dir), "GIT_WORK_TREE": str(checkout.path)}


def pinned_for(trust: Any) -> contextlib.AbstractContextManager[None]:
    """:func:`pinned` to :func:`record_env`'s record; a no-op outside M."""
    env = record_env(trust)
    if env is None:
        return contextlib.nullcontext()
    return pinned(Path(env["GIT_DIR"]), Path(env["GIT_WORK_TREE"]))


def nested_repository(directory: Path, checkout: Path) -> Path | None:
    """The nearest directory from ``directory`` up to, not including,
    ``checkout`` that holds a ``.git`` entry: a submodule or nested repository,
    whose files the checkout's own git does not track (ticket 0104). Stdlib
    only: the Stop hook loads this module standalone."""
    directory, checkout = Path(directory).resolve(), Path(checkout).resolve()
    for candidate in (directory, *directory.parents):
        if candidate == checkout or checkout not in candidate.parents:
            return None
        if os.path.lexists(candidate / ".git"):
            return candidate
    return None


@functools.cache
def engine_version() -> tuple[str | None, str]:
    """The engine version from :data:`PLUGIN_JSON`, or None and why not (FR-7)."""
    try:
        version = json.loads(PLUGIN_JSON.read_text(encoding="utf-8")).get("version")
    except (OSError, ValueError, AttributeError) as exc:
        return None, f"cannot read the engine version from {PLUGIN_JSON}: {exc}"
    if version_key(version) is None:
        return None, f"{PLUGIN_JSON} has no valid version (got {version!r})"
    return str(version), ""


def version_key(version: object) -> tuple[int, int, int] | None:
    """``major.minor.patch`` as integers; None unless exactly three integer parts."""
    if not isinstance(version, str):
        return None
    parts = version.split(".")
    if len(parts) != 3 or not all(part.isascii() and part.isdigit() for part in parts):
        return None
    major, minor, patch = (int(part) for part in parts)
    return major, minor, patch


def _git(cwd: Path, *args: str, env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    extra = _PINNED.get()
    if extra:
        env = {**(env if env is not None else os.environ), **extra}
    try:
        return subprocess.run(  # nosec B603 B607: fixed git argv, no shell
            ["git", "-C", str(cwd), *args], capture_output=True, text=True, check=False,
            timeout=GIT_TIMEOUT, env=env,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise StampError(f"git {args[0]} could not run in {cwd}: {exc}") from exc


def _out(cwd: Path, *args: str, env: dict[str, str] | None = None) -> str:
    proc = _git(cwd, *args, env=env)
    if proc.returncode != 0:
        raise StampError(f"git {' '.join(args)} failed in {cwd}: {proc.stderr.strip()}")
    return proc.stdout.strip()


def toplevel(directory: Path) -> Path | None:
    """The top level of ``directory``'s checkout, None outside git."""
    try:
        proc = _git(directory, "rev-parse", "--show-toplevel")
    except StampError:
        return None
    return Path(proc.stdout.strip()).resolve() if proc.returncode == 0 else None


def common_dir(directory: Path) -> Path | None:
    """``directory``'s git common directory, None outside git."""
    try:
        proc = _git(directory, "rev-parse", "--git-common-dir")
    except StampError:
        return None
    return (directory / proc.stdout.strip()).resolve() if proc.returncode == 0 else None


def digest(checkout: Path) -> str:
    """The content digest of the checkout holding ``checkout`` (FR-2)."""
    try:
        return _digest(checkout)
    except OSError as exc:
        raise StampError(f"cannot digest {checkout}: {exc}") from exc


def _digest(checkout: Path) -> str:
    top = toplevel(Path(checkout))
    if top is None:
        raise StampError(f"{checkout} is not in a git checkout")
    real = Path(_out(top, "rev-parse", "--path-format=absolute", "--git-path", "index"))
    unborn = _git(top, "rev-parse", "--verify", "--quiet", "HEAD").returncode != 0
    with tempfile.TemporaryDirectory(prefix="gate-stamp-") as scratch:
        index = Path(scratch) / "index"
        if real.is_file() and not unborn:
            # copy2 keeps the index's mtime, which git's racy-entry check compares
            # file mtimes against: a fresh mtime would let a same-size edit made in
            # the same second as the last index write pass as unchanged.
            shutil.copy2(real, index)
        env = {**os.environ, "GIT_INDEX_FILE": str(index)}
        hidden = _hidden(top, env)
        if hidden:
            raise StampError(
                "files marked assume-unchanged or skip-worktree cannot be digested: "
                + ", ".join(hidden[:10])
                + " (clear them with `git update-index --no-assume-unchanged "
                "--no-skip-worktree <path>`, or `git sparse-checkout disable`)")
        _out(top, "add", "-A", "--", ":/", env=env)
        excluded = [f":(glob)**/{name}/**" for name in EXCLUDED_DIRS]
        excluded += [f":(glob)**/{name}" for name in EXCLUDED_FILES]
        _out(top, "rm", "-r", "-q", "--cached", "--ignore-unmatch", "--", *excluded, env=env)
        return _out(top, "write-tree", env=env)


def counted(path: str) -> bool:
    """Whether a repository-relative path counts toward the digest."""
    parts = Path(path).parts
    return not (any(part in EXCLUDED_DIRS for part in parts[:-1]) or
                (parts and parts[-1] in EXCLUDED_FILES))


def uncommitted(checkout: Path) -> list[str]:
    """Staged, unstaged and untracked-not-ignored paths that count toward the digest."""
    proc = _git(Path(checkout), "status", "--porcelain=v1", "-z", "--untracked-files=all")
    if proc.returncode != 0:
        raise StampError(f"git status failed in {checkout}: {proc.stderr.strip()}")
    listed = proc.stdout  # not stripped: the first entry's status may begin with a space
    paths: list[str] = []
    tokens = iter(listed.split("\0"))
    for token in tokens:
        if len(token) < 4:
            continue
        moved = [token[3:]]
        if "R" in token[:2] or "C" in token[:2]:
            # A staged rename or copy names its source next: a graded file moved
            # into an excluded path still changes what delivery would merge.
            moved.append(next(tokens, ""))
        paths += [path for path in moved if path and counted(path)]
    return paths


def _hidden(top: Path, env: dict[str, str]) -> list[str]:
    """Counted paths git is told not to look at (assume-unchanged, skip-worktree).

    ``git add -A`` and ``git status`` both skip them, so a file the gate graded
    could differ from the blob a digest or a delivery holds."""
    listed = _git(top, "ls-files", "-v", "-z", env=env)
    if listed.returncode != 0:
        raise StampError(f"git ls-files failed in {top}: {listed.stderr.strip()}")
    hidden: list[str] = []
    for token in listed.stdout.split("\0"):
        if len(token) < 3:
            continue
        tag, path = token[0], token[2:]
        if (tag.islower() or tag == "S") and counted(path):
            hidden.append(path)
    return hidden


def changed_paths(checkout: Path, before: str, after: str) -> list[str]:
    """Paths that differ between two digests of the same repository."""
    listed = _out(Path(checkout), "diff-tree", "-r", "--name-only", "--no-renames", before, after)
    return [line for line in listed.splitlines() if line]


def config_hash(trusted_dir: Path, *, branch: str | None) -> str:
    """A hash of the trusted grading files; an absent file hashes as absent.

    It also covers ``branch``'s entries in the trusted retired-tests file
    (ticket 0105), so a retirement for this branch makes its stamp stale and
    one for another branch does not."""
    h = hashlib.sha256()
    for rel in GRADING_FILES:
        h.update(rel.encode() + b"\0")
        try:
            h.update(b"1" + (Path(trusted_dir) / rel).read_bytes())
        except FileNotFoundError:
            h.update(b"0")
        except OSError as exc:
            raise StampError(f"cannot read the grading file {rel}: {exc}") from exc
        h.update(b"\0")
    try:
        h.update(b"retired\0" + retired_tests.digest_for(Path(trusted_dir), branch))
    except retired_tests.RetiredTestsError as exc:
        raise StampError(str(exc)) from exc
    return h.hexdigest()


def stamp_path(directory: Path) -> Path | None:
    """Where ``directory``'s stamp lives, None outside git."""
    directory = Path(directory).resolve()
    top = toplevel(directory)
    common = common_dir(directory)
    if top is None or common is None:
        return None
    offset = directory.relative_to(top).as_posix() if directory != top else "."
    key = hashlib.sha256(f"{top}\0{offset}".encode()).hexdigest()
    return common / _STAMPS / f"{key}.json"


def record(
    directory: Path, trusted_dir: Path, current: str, outcome: str, failing: list[str],
    *, config: str | None = None, branch: str | None = None,
) -> str | None:
    """Write ``directory``'s stamp atomically; the failure reason, or None.

    ``config`` is the grading-file hash the run graded with (default: hashed now).
    Outside git nothing is written and None is returned."""
    path = stamp_path(Path(directory))
    if path is None:
        return None
    try:
        config = config if config is not None else config_hash(Path(trusted_dir), branch=branch)
    except StampError as exc:
        return str(exc)
    engine, why = engine_version()
    if engine is None:
        return why
    body = {
        "engine": engine,
        "digest": current,
        "config": config,
        "outcome": outcome,
        "failing": list(failing),
        "time": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(prefix=".stamp-", dir=path.parent)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(body, handle)
            os.replace(tmp, path)
        except BaseException:
            Path(tmp).unlink(missing_ok=True)
            raise
    except OSError as exc:
        return f"cannot write {path}: {exc}"
    return None


def read(directory: Path) -> dict[str, Any] | None:
    """``directory``'s stamp, None when absent or unparseable (NFR-2)."""
    path = stamp_path(Path(directory))
    if path is None:
        return None
    try:
        body = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(body, dict):
        return None
    shape = (("digest", str), ("config", str), ("outcome", str), ("failing", list))
    if not all(isinstance(body.get(name), kind) for name, kind in shape):
        return None
    return body


def check(directory: Path, trusted_dir: Path, *, branch: str | None = None) -> Verdict:
    """Whether ``directory`` holds a ``promote`` stamp for its current files (FR-6)."""
    try:
        current = digest(Path(directory))
    except StampError as exc:
        return Verdict(False, f"cannot digest the checkout: {exc}", "", None)
    stamp = read(Path(directory))
    if stamp is None:
        return Verdict(False, "no stamp", current, None)
    stamped = stamp["digest"]
    if stamped != current:
        return Verdict(False, "stale digest", current, stamped)
    engine = stamp.get("engine")
    key = version_key(engine)
    if key is None:
        return Verdict(False, "stamp has no valid engine version", current, stamped)
    minimum = version_key(MIN_STAMP_ENGINE)
    if minimum is None or key < minimum:
        return Verdict(
            False, f"stamped by engine {engine}, older than the minimum {MIN_STAMP_ENGINE}; "
            "re-run the gate (restart the MCP server first if it predates the upgrade)",
            current, stamped)
    try:
        grading = config_hash(Path(trusted_dir), branch=branch)
    except StampError as exc:
        return Verdict(False, str(exc), current, stamped)
    if stamp["config"] != grading:
        return Verdict(False, "changed grading files", current, stamped)
    if stamp["outcome"] != "promote":
        failing = ", ".join(str(name) for name in stamp["failing"]) or "none named"
        return Verdict(
            False, f"stamped outcome {stamp['outcome']} (failing: {failing})", current, stamped)
    return Verdict(True, "", current, stamped)
