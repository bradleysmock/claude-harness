#!/usr/bin/env python3
"""Stop hook: every review-ready ticket must hold a passing gate stamp (ticket 0099).

The hook runs no lint, type or test tool. ``gate_run_on_dir`` records each full
run's verdict against the exact files it graded (``lib/gate_stamp.py``); this
hook only checks that record, so it agrees with the gate exactly and finishes
in seconds.

- Project (FR-3): the nearest directory at or above ``cwd`` holding
  ``.tickets/`` or ``.harness.toml``; failing that, the nearest ancestor holding
  ``.git`` whose single immediate child holds ``.tickets/``. With none, the hook
  exits 0 and runs no git command.
- Candidates (FR-4): from ``git worktree list``. A ``ticket/<slug>`` worktree
  whose status (read through the backend's ``status_dir``) is ``review-ready``;
  a ``batch/<lead>`` worktree with a review-ready member in its
  ``.harness/batch-members`` manifest, gated once in place of its members' own
  worktrees. A batch worktree without a manifest blocks.
- Sentinel (FR-5): the main project's ``.tickets/.active`` may narrow gating to
  one ticket (its slug) or one batch (``batch-<lead>``).
- Each candidate passes only with a ``promote`` stamp for its current files and
  grading configuration (FR-6), and no net-new unexplained suppression (FR-7).
- A block that repeats unchanged is released with a notice (FR-8,
  ``lib/stop_release.py``); delivery checks the stamp itself.
"""

from __future__ import annotations

import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import traceback
from dataclasses import dataclass
from pathlib import Path
from types import ModuleType

# The hook runs as a script from `hooks/`; `lib` lives at the plugin root. Only
# stdlib-only modules are imported, never the gate suite.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from lib import (  # noqa: E402  (must follow the sys.path insert above)
    gate_stamp,
    ledger_events,
    stop_release,
    storage,
    trusted_root,
    worktrees,
)
from lib.storage.base import InvalidIdentifier  # noqa: E402  (same)

HOOK = "stop_full_gate"
#: Seconds any one git call may take.
GIT_TIMEOUT = 60
MANIFEST = Path(".harness") / "batch-members"
_SLUG = re.compile(r"\d{4}-[A-Za-z0-9._-]+")


class BlockError(Exception):
    """A condition that blocks the turn without naming a candidate's stamp."""


@dataclass(frozen=True)
class TicketContext:
    """One candidate: a review-ready ticket's worktree, or a batch's."""

    #: The ticket slug, or ``batch-<lead>`` for a batch.
    name: str
    #: Where the ticket's status was read; None for a batch.
    ticket_dir: Path | None
    #: The checkout root.
    worktree_dir: Path
    #: The project directory inside the checkout (root plus the monorepo offset).
    project_dir: Path
    #: The checkout's branch (ticket 0108), adopted or the claim's own; None for a batch.
    branch: str | None = None


# ── FR-3: the project, found without git ────────────────────────────────────

def find_project(cwd: Path) -> Path | None:
    """The harness project for ``cwd``, or None. Reads the filesystem only."""
    cwd = cwd.resolve()
    for directory in (cwd, *cwd.parents):
        if (directory / ".tickets").is_dir() or (directory / ".harness.toml").is_file():
            return directory
    for directory in (cwd, *cwd.parents):
        if (directory / ".git").exists():
            try:
                children = [c for c in directory.iterdir() if c.is_dir() and (c / ".tickets").is_dir()]
            except OSError:
                return None
            return children[0] if len(children) == 1 else None
    return None


# ── FR-4 / FR-5: candidates ─────────────────────────────────────────────────

def _review_ready(status_dir: Path) -> bool:
    """Whether ``status_dir/status.md`` says review-ready; absent is not."""
    path = status_dir / "status.md"
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return False
    except (OSError, UnicodeDecodeError) as exc:
        raise storage.StorageReadError(f"cannot read {path}: {exc}") from exc
    return any(line.strip() == "status: review-ready" for line in text.splitlines())


def _manifest(project_dir: Path) -> list[str]:
    path = project_dir / MANIFEST
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError as exc:
        raise BlockError(
            f"the batch worktree {project_dir} has no member manifest {path}; "
            "write it (one member slug per line) as autopilot-batch Step 1 does"
        ) from exc
    except (OSError, UnicodeDecodeError) as exc:
        raise storage.StorageReadError(f"cannot read {path}: {exc}") from exc
    return [line.strip() for line in text.splitlines() if line.strip()]


def read_active(main_project: Path) -> str | None:
    path = main_project / ".tickets" / ".active"
    try:
        value = path.read_text(encoding="utf-8", errors="replace").strip()
    except OSError:
        return None
    return value or None


def _narrow(found: list[TicketContext], active: str | None) -> list[TicketContext]:
    """Apply the sentinel (FR-5); an unrecognised value is ignored with a warning."""
    if active is None:
        return found
    if active.startswith("batch-") or _SLUG.fullmatch(active):
        narrowed = [c for c in found if c.name == active]
        if narrowed or not found:
            return narrowed
        why = "names no review-ready ticket or batch"  # a stale sentinel must not hide the rest
    else:
        why = "is neither a ticket slug nor batch-<lead>"
    sys.stderr.write(
        f"{HOOK}: ignoring .tickets/.active ({active!r}): it {why}; "
        "gating every review-ready ticket\n"
    )
    return found


def discover_tickets_to_gate(project: Path) -> list[TicketContext]:
    """Every candidate to check this turn, narrowed by the sentinel.

    Raises ``storage.StorageError``, ``worktrees.WorktreeError`` or ``BlockError``
    when what to gate cannot be established: the caller blocks."""
    backend = storage.get_backend(project)
    if gate_stamp.toplevel(project) is None:
        return []  # no git: no worktrees, so nothing can be review-ready in one
    entries = worktrees.branch_map(project)
    main_project = worktrees.main_project_dir(project, entries)
    offset = worktrees.project_offset(project)
    tickets: list[tuple[str, worktrees.Entry]] = []
    batches: list[worktrees.Entry] = []
    for entry in entries[1:]:
        # A detached worktree (mid-rebase) has no branch to name it; delivery
        # still refuses it without a stamp.
        if entry.prunable or entry.branch is None or not entry.path.is_dir():
            continue
        if entry.branch.startswith("ticket/"):
            tickets.append((entry.branch.removeprefix("ticket/"), entry))
        elif entry.branch.startswith("batch/"):
            batches.append(entry)

    found: list[TicketContext] = []
    members: set[str] = set()
    for entry in batches:
        project_dir = entry.path / offset
        listed = _manifest(project_dir)
        members.update(listed)
        statuses = [backend.status_dir(main_project, entry.path, m) for m in listed]
        if any(_review_ready(s) for s in statuses):
            name = worktrees.dir_name(entry.branch or "")
            found.append(TicketContext(name, None, entry.path.resolve(), project_dir.resolve()))
    records: list[dict] | None = None  # the ledger, read at most once (0108)
    for slug, entry in tickets:
        try:
            status_dir = backend.status_dir(main_project, entry.path, slug)
        except InvalidIdentifier:
            status_dir = None
        if status_dir is None or not (status_dir / "status.md").exists():
            # Not the claim's own checkout: is the branch adopted by an open
            # ticket? An unreadable ledger raises, and the caller blocks.
            if records is None:
                records = backend.ledger_read(main_project)
            claimed = ledger_events.ticket_for_branch(records, entry.branch or "")
            if claimed is None:
                continue  # not a harness ticket branch, or not adopted
            slug = claimed
            status_dir = backend.status_dir(main_project, entry.path, slug)
        if slug in members:
            continue  # gated through its batch worktree
        if _review_ready(status_dir):
            found.append(TicketContext(
                slug, status_dir, entry.path.resolve(), (entry.path / offset).resolve(), entry.branch))
    return _narrow(found, read_active(main_project))


# ── FR-7: repair integrity ──────────────────────────────────────────────────

def _load_repair_integrity() -> ModuleType | None:
    """Load gates/repair_integrity.py by file path, bypassing ``gates/__init__.py``
    (which imports ``lib.models``) so the hook never loads the gate suite."""
    module_path = Path(__file__).resolve().parent.parent / "gates" / "repair_integrity.py"
    if not module_path.is_file():
        return None
    spec = importlib.util.spec_from_file_location("repair_integrity", module_path)
    if spec is None or spec.loader is None:
        return None
    module = importlib.util.module_from_spec(spec)
    # Register before exec: @dataclass resolves cls.__module__ via sys.modules.
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def worktree_diff_against_main(worktree_dir: Path, env: dict[str, str] | None = None) -> str:
    """Unified diff of the worktree against main (empty string on any failure).

    ``env`` pins git to the worktree's record in the main checkout (ticket 0104),
    so a rewritten ``.git`` file cannot hide what the branch added."""
    if shutil.which("git") is None:
        return ""
    try:
        completed = subprocess.run(
            ["git", "-C", str(worktree_dir), "diff", "refs/heads/main"],
            capture_output=True, text=True, timeout=GIT_TIMEOUT, check=False,
            env=None if env is None else {**os.environ, **env},
        )
    except (OSError, subprocess.TimeoutExpired):
        return ""
    return completed.stdout if completed.returncode == 0 else ""


def unexplained_suppressions(worktree_dir: Path, env: dict[str, str] | None = None) -> list[str]:
    """Net-new unexplained suppression pragmas in the worktree diff, as a
    one-item report section; [] when there are none or on any failure."""
    repair_integrity = _load_repair_integrity()
    if repair_integrity is None:
        return []
    diff = worktree_diff_against_main(worktree_dir, env)
    if not diff:
        return []
    bare = [s for s in repair_integrity.added_suppressions(diff) if not s.explained]
    if not bare:
        return []
    lines = [f"net-new unexplained suppression pragma(s): {len(bare)}"]
    for s in bare:
        lines.append(f"  {s.file}: [{s.marker}] {s.excerpt}")
    lines.append("Add a reason suffix (e.g. '# nosec: <why>') or fix the underlying issue.")
    return ["\n".join(lines)]


# ── FR-6: the stamp ─────────────────────────────────────────────────────────

def stamp_section(candidate: TicketContext, main_project: Path) -> str | None:
    """Why ``candidate`` has no passing stamp, or None when it has one."""
    call = f'gate_run_on_dir("{candidate.project_dir}", "auto", "{main_project}")'
    try:
        trust = trusted_root.resolve(trusted_root.anchor(main_project), candidate.project_dir)
    except trusted_root.TrustError as exc:
        return f"its grading configuration cannot be established: {exc}"
    try:
        with gate_stamp.pinned_for(trust):  # never through the checkout's own .git (0104)
            verdict = gate_stamp.check(candidate.project_dir, trust.t, branch=trust.branch)
    except gate_stamp.StampError as exc:
        return f"its gate stamp cannot be read: {exc}"
    if verdict.ok:
        return None
    return "\n".join([
        f"no passing gate stamp: {verdict.reason}",
        f"  current digest: {verdict.digest or 'unknown'}",
        f"  stamped digest: {verdict.stamped or 'none'}",
        f"Run {call} and fix what it reports.",
    ])


def _record_env(candidate: TicketContext, main_project: Path) -> dict[str, str] | None:
    """Git pinned to the candidate's record (ticket 0104); None when it cannot be
    (the stamp section already blocks such a candidate)."""
    try:
        trust = trusted_root.resolve(trusted_root.anchor(main_project), candidate.project_dir)
        return gate_stamp.record_env(trust)
    except (trusted_root.TrustError, gate_stamp.StampError):
        return None


def collect(project: Path) -> tuple[list[str], Path | None]:
    """The block sections for this turn and the main project (None outside git)."""
    candidates = discover_tickets_to_gate(project)
    if not candidates:
        return [], None
    main_project = worktrees.main_project_dir(project)
    sections: list[str] = []
    for candidate in candidates:
        parts: list[str] = []
        stamp = stamp_section(candidate, main_project)
        if stamp:
            parts.append(stamp)
        suppressions = unexplained_suppressions(candidate.worktree_dir, _record_env(candidate, main_project))
        if suppressions:
            parts.append("=== repair-integrity ===\n" + "\n\n".join(suppressions))
        if parts:
            on = f"branch: {candidate.branch}\n" if candidate.branch else ""
            sections.append(f"--- {candidate.name} ---\n{on}" + "\n\n".join(parts))
    return sections, main_project


def _payload() -> dict[str, object]:
    try:
        payload = json.load(sys.stdin)
    except json.JSONDecodeError:
        return {}
    return payload if isinstance(payload, dict) else {}


def main() -> int:
    try:
        payload = _payload()
        cwd = Path(str(payload.get("cwd") or "") or Path.cwd())
        session = str(payload.get("session_id") or "") or None
        project = find_project(cwd)
    except Exception as exc:  # noqa: BLE001 - last resort: exiting 1 would let the turn end unchecked
        sys.stderr.write(
            f"{HOOK} blocked completion — cannot read the hook input: {type(exc).__name__}: {exc}\n")
        traceback.print_exc(file=sys.stderr)
        return 2
    if project is None:
        return 0
    trace = ""
    try:
        sections, _main = collect(project)
        message = ""
        if sections:
            message = (
                f"{HOOK} blocked completion — review-ready work without a passing gate:\n\n"
                + "\n\n".join(sections)
                + "\n\nFix the failures before presenting Checkpoint 2.\n"
            )
    except (storage.StorageError, worktrees.WorktreeError, BlockError, OSError) as exc:
        message = f"{HOOK} blocked completion — cannot read tickets: {exc}\n"
    except Exception as exc:  # noqa: BLE001 - last resort: a Stop hook exiting 1 would let the turn end unchecked
        message = f"{HOOK} blocked completion — unexpected error: {type(exc).__name__}: {exc}\n"
        trace = traceback.format_exc()  # shown, but kept out of the message the release compares
    common = gate_stamp.common_dir(project)
    if not message:
        stop_release.clear(HOOK, session, common)
        return 0
    if stop_release.should_block(HOOK, session, message, common):
        sys.stderr.write(message + trace)
        return 2
    sys.stderr.write(
        f"{HOOK}: notice — the same block as last time, released so the turn can end; "
        "delivery still refuses it.\n\n" + message
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
