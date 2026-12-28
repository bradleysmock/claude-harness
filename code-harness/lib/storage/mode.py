"""Which mode this clone is in, and whether it may be (ticket 0089).

The committed setting names the project's mode; `.harness/local.toml` may only
tighten it to `local`. The mode a clone last used is recorded, and a different
one is accepted only when a migration explains it: a new project epoch that the
ledger agrees with, or `migrate-storage --this-clone`, which records the state
itself. Anything else fails rather than quietly reading the wrong place.

With no setting, a repository whose git ignores `.tickets/` and tracks nothing
there runs in `local` mode: the committed backend could not add a ticket file."""
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

from lib import gitio, settings
from lib.storage import exclude, guard, layout
from lib.storage.base import StorageConfigError, StorageReadError

STATE_FILE = ".harness/storage.json"


@dataclass(frozen=True)
class State:
    mode: str
    epoch: str | None = None
    override: bool = False


def read_state(main: Path) -> State | None:
    path = main / STATE_FILE
    if not path.exists():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return State(str(data["mode"]), data.get("epoch"), bool(data.get("override")))
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise StorageConfigError(f"unreadable {path}: {exc}") from exc


def write_state(main: Path, state: State) -> None:
    """Record the mode in use, keeping git's excludes in step with it."""
    if state.mode == "local":
        exclude.add(main)
    elif state.mode == "github":
        exclude.add(main, layout.GITHUB)
    path = main / STATE_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    data = {"mode": state.mode, "epoch": state.epoch, "override": state.override}
    path.write_text(json.dumps(data) + "\n", encoding="utf-8")


def local_tickets(main: Path) -> list[str]:
    """Names of tickets held only in this clone's local directory."""
    root = layout.local_root(main)
    names: list[str] = []
    for base in (root, *(root / folder for folder in (layout.COMPLETED, "cancelled", "abandoned"))):
        if base.is_dir():
            names += [c.name for c in base.iterdir() if c.is_dir() and c.name[:4].isdigit()]
    return sorted(names)


def open_local_tickets(main: Path) -> list[str]:
    """Numbers this clone claimed locally and has not closed, that still have files."""
    root = layout.local_root(main)
    if not root.is_dir():
        return []
    return sorted(c.name for c in root.iterdir() if c.is_dir() and c.name[:4].isdigit())


#: A path the committed backend would `git add` for a new ticket.
_TICKET_PROBE = f"{layout.TICKETS_DIR}/0000-probe/status.md"


def tickets_ignored(main: Path) -> bool:
    """Whether the repository keeps ticket files out of git: git ignores a new
    ticket's path and tracks nothing under `.tickets/`. A git failure answers no."""
    ignored = gitio.git(main, "check-ignore", "-q", "--no-index", _TICKET_PROBE, check=False)
    if ignored.returncode != 0:
        return False
    tracked = gitio.git(main, "ls-files", "--", f"{layout.TICKETS_DIR}/", check=False)
    return tracked.returncode == 0 and not tracked.stdout.strip()


def effective_mode(
    project: settings.TicketSettings, override: str | None, *, tickets_ignored: bool
) -> str:
    """The mode the settings name, except that the default becomes `local` where
    the repository ignores its tickets: committed tickets cannot exist there."""
    named = override or project.storage
    if named == "committed" and project.epoch is None and tickets_ignored:
        return "local"
    return named


def _shared_claims(main: Path) -> bool:
    try:
        return any(r.get("event") == "claim" for r in gitio.ledger_read(main))
    except gitio.LedgerReadError as exc:
        raise StorageReadError(str(exc)) from exc


def _committed_tickets(main: Path) -> bool:
    completed = layout.completed_root(main)
    return completed.is_dir() and any(c.is_dir() for c in completed.iterdir())


def _ledger_epoch(main: Path, wanted: str) -> str | None:
    try:
        found = guard.ledger_epoch(gitio.ledger_read(main))
        if found != wanted and gitio.has_remote(main):
            gitio.fetch_ledger(main, timeout=guard.FETCH_TIMEOUT_SECONDS)
            found = guard.ledger_epoch(gitio.ledger_read(main))
    except gitio.LedgerReadError as exc:
        raise StorageReadError(str(exc)) from exc
    return found


def resolve(main: Path) -> str:
    """The mode this clone operates in, recording an accepted change."""
    try:
        project = settings.load_ticket_settings(main)
        override = settings.load_ticket_override(main)
    except settings.SettingsError as exc:
        raise StorageConfigError(str(exc)) from exc
    detects = override is None and project.storage == "committed" and project.epoch is None
    ignored = detects and tickets_ignored(main)
    mode = effective_mode(project, override, tickets_ignored=ignored)
    state = read_state(main)
    pinned = override is not None and project.storage != "local"
    wanted = State(mode, project.epoch, pinned)
    how = "run `ticket migrate-storage` to change modes"

    if state is None:
        if pinned:
            raise StorageConfigError(f"the local override was added without a migration; {how} (--this-clone)")
        if mode == "committed" and project.epoch is None:
            return mode  # the default: nothing to remember
        if mode == "local" and project.epoch is None and not (ignored or tickets_ignored(main)) and (
            _committed_tickets(main) or _shared_claims(main)
        ):
            raise StorageConfigError(f"the mode is `local` but committed tickets exist; {how}")
    elif mode == state.mode:
        if project.epoch == state.epoch and pinned == state.override:
            return mode
    else:
        if state.override and override is None and local_tickets(main):
            raise StorageConfigError(
                f"the local override was removed while local tickets exist "
                f"({', '.join(local_tickets(main))}); {how} (--this-clone)"
            )
        switched = project.epoch is not None and project.epoch != state.epoch
        if not switched:
            raise StorageConfigError(
                f"this clone last used `{state.mode}` but the settings now say `{mode}` "
                f"without a new epoch; {how}"
            )
        if state.mode == "local" and mode != "local" and open_local_tickets(main):
            raise StorageConfigError(
                f"this clone still has in-flight local tickets ({', '.join(open_local_tickets(main))}); "
                "run `ticket migrate-storage --to local --this-clone --apply`, finish or "
                "cancel them, then return with `--to {mode} --this-clone`"
            )
    if project.epoch is not None and not pinned and _ledger_epoch(main, project.epoch) != project.epoch:
        raise StorageConfigError(
            f"{settings.SETTINGS_FILE} is at epoch {project.epoch} but the ledger is not; "
            "fetch and update this checkout"
        )
    write_state(main, wanted)
    return mode
