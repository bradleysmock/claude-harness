"""Write refusal under a migration marker or a stale mode epoch (ticket 0088).

A migration (0089) records two kinds of ledger event: `migration-marker`
(`state: set|cleared`) while it runs, and `epoch` once the project has switched
mode. A clone whose `.harness.toml` `[tickets] epoch` differs from the ledger's
must not write: it would put a ticket where nobody else is looking.
"""
from __future__ import annotations

from pathlib import Path

from lib import gitio, settings, worktrees
from lib.storage.base import StorageReadError, StorageRefused

MARKER_EVENT = "migration-marker"
EPOCH_EVENT = "epoch"
#: Per-clone memory that this clone has seen an epoch; once it has, a ledger it
#: cannot refresh blocks writes instead of being tolerated.
SEEN_FILE = ".harness/tickets-epoch"
FETCH_TIMEOUT_SECONDS = gitio.FETCH_TIMEOUT_SECONDS


def main_dir(project: Path) -> Path:
    """The main checkout's project dir; `project` itself outside git."""
    # Every lookup comes through here (hooks included), so answer the common case
    # without a subprocess: `.git` as a directory marks the main checkout, where
    # `project` already is the answer. A linked worktree has a `.git` file.
    resolved = project.resolve()
    for candidate in (resolved, *resolved.parents):
        marker = candidate / ".git"
        if marker.is_dir() and (marker / "HEAD").is_file():
            return resolved
        if marker.exists():
            break
    try:
        # LC_ALL=C: "not a git repository" is matched below, so it must not be translated.
        probe = gitio.git(
            project, "rev-parse", "--is-inside-work-tree", check=False, env={"LC_ALL": "C"}
        )
        if probe.returncode != 0:
            if "not a git repository" in probe.stderr.lower():
                return project
            raise StorageReadError(f"git cannot inspect {project}: {probe.stderr.strip()}")
        if probe.stdout.strip() != "true":
            return project
        return worktrees.main_project_dir(project)
    except (OSError, worktrees.WorktreeError) as exc:
        raise StorageReadError(f"git cannot inspect {project}: {exc}") from exc


def marker_is_set(records: list[dict]) -> bool:
    state = [r.get("state") for r in records if r.get("event") == MARKER_EVENT]
    return bool(state) and state[-1] != "cleared"


def ledger_epoch(records: list[dict]) -> str | None:
    epochs = [r.get("epoch") for r in records if r.get("event") == EPOCH_EVENT]
    return str(epochs[-1]) if epochs and epochs[-1] is not None else None


def _seen_path(project: Path) -> Path:
    return main_dir(project) / SEEN_FILE


def seen_epoch(project: Path) -> str | None:
    try:
        return _seen_path(project).read_text(encoding="utf-8").strip() or None
    except FileNotFoundError:
        return None
    except (OSError, UnicodeDecodeError) as exc:
        raise StorageReadError(f"cannot read {_seen_path(project)}: {exc}") from exc


def check_records(project: Path, records: list[dict]) -> None:
    """Refuse unless `records` allow this clone to write."""
    if marker_is_set(records):
        raise StorageRefused(
            "a ticket storage migration is in progress (ledger marker set); "
            "no ticket writes until it finishes"
        )
    current = ledger_epoch(records)
    configured = settings.load_ticket_settings(main_dir(project)).epoch
    if current != configured:
        raise StorageRefused(
            f"ticket storage epoch mismatch: the ledger is at {current!r} but "
            f"{settings.SETTINGS_FILE} says {configured!r} — update this checkout"
        )
    if current is not None and seen_epoch(project) != current:
        path = _seen_path(project)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f"{current}\n", encoding="utf-8")


def check_writable(project: Path, backend) -> None:
    """Refresh the ledger (tolerating offline unless an epoch has been seen) and
    refuse if it forbids writes."""
    if not backend.ledger_fetch(project) and seen_epoch(project) is not None:
        raise StorageRefused(
            "cannot refresh the ticket ledger, and this clone has seen a storage "
            "epoch — reconnect before writing"
        )
    check_records(project, backend.guard_records(project))
