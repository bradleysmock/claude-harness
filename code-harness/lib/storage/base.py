"""The ticket storage interface (ticket 0088).

A directory of ticket files is the working form; a backend decides how it is
persisted. Commands, flows, hooks, and gates reach tickets only through this
interface (directly or via the `ticket` CLI), so a backend plugs in without
editing them.

Reads (`read`, `list_refs`, `read_at`) never use the network. `None` means absent;
anything else that goes wrong raises `StorageReadError`.
"""
from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol, runtime_checkable

from lib.gitio import LedgerRef


class StorageError(RuntimeError):
    """Any storage failure; callers fail closed."""


class StorageReadError(StorageError):
    """A ticket artifact or the ledger exists but could not be read."""


class StorageConfigError(StorageError):
    """Unknown or incomplete backend, or a bad settings file."""


class StorageRefused(StorageError):
    """A write refused: migration marker, stale mode epoch, or unverifiable."""


class InvalidIdentifier(StorageError, ValueError):
    """A ticket id, document name, or control key/value outside the allow-list."""


#: A bare four-digit number or a full `XXXX-slug`.
_IDENT = re.compile(r"\d{4}(?:-[A-Za-z0-9_][A-Za-z0-9._-]*)?")
_DOC = re.compile(r"[A-Za-z0-9_][A-Za-z0-9._-]*(?:/[A-Za-z0-9_][A-Za-z0-9._-]*)*")

ACTIVE_STATUSES = (
    "claimed", "open", "requirements", "solution", "implementing",
    "review-ready", "changes-requested",
)
TERMINAL_STATUSES = ("done", "cancelled", "abandoned")
STATUSES = ACTIVE_STATUSES + TERMINAL_STATUSES
OUTCOMES = ("delivered", "cancelled", "abandoned")
PHASES = ("build", "deliver")


def check_ident(ident: str) -> str:
    if not isinstance(ident, str) or not _IDENT.fullmatch(ident) or ".." in ident:
        raise InvalidIdentifier(f"invalid ticket id {ident!r}: expected XXXX or XXXX-slug")
    return ident


def check_document(name: str) -> str:
    if not isinstance(name, str) or not _DOC.fullmatch(name) or ".." in name:
        raise InvalidIdentifier(f"invalid ticket document name {name!r}")
    return name


def contained(path: Path, root: Path) -> Path:
    """`path`, once it is known to resolve inside `root` (symlinks followed)."""
    try:
        resolved = path.resolve()
        resolved.relative_to(root.resolve())
    except (OSError, RuntimeError, ValueError) as exc:
        raise InvalidIdentifier(f"{path} resolves outside the ticket root {root}") from exc
    return path


@dataclass(frozen=True)
class TicketRef:
    """One ticket directory visible from a checkout."""

    slug: str
    path: Path
    completed: bool

    @property
    def number(self) -> str:
        return self.slug[:4]


#: Where a closed ticket is filed; also the order duplicates are resolved in.
CLOSED_FOLDERS = ("completed", "cancelled", "abandoned")


@dataclass(frozen=True)
class ClosedTicket:
    """A closed ticket as a migration moves it: every file, byte for byte."""

    slug: str
    folder: str  # one of CLOSED_FOLDERS
    files: dict[str, bytes]

    @property
    def number(self) -> str:
        return self.slug[:4]


@dataclass(frozen=True)
class Capabilities:
    may_publish_documents: bool = True
    untrusted_documents: bool = False


@dataclass(frozen=True)
class PublishResult:
    status: str  # "nothing" | "committed" | "pushed" | "rejected" | "remote-changed"
    detail: str = ""


@dataclass(frozen=True)
class FetchResult:
    # "updated" | "unchanged" | "no-remote" | "offline" | "dirty" | "diverged"
    # | "remote-changed"
    status: str
    changed: tuple[str, ...] = ()
    detail: str = ""


@runtime_checkable
class TicketStorage(Protocol):
    """What a backend provides. `project` is a checkout's project directory."""

    name: str
    capabilities: Capabilities
    ledger: LedgerRef

    # ledger (number allocation and lifecycle events)
    def ledger_read(self, project: Path) -> list[dict]: ...
    def ledger_fetch(self, project: Path) -> bool: ...
    def guard_records(self, project: Path) -> list[dict]: ...
    def status_dir(self, project: Path, checkout: Path, slug: str) -> Path: ...
    def approval_key(self, directory: Path, fields: dict[str, str]) -> str: ...
    def ledger_append(
        self, project: Path, build: Callable[[list[dict]], tuple[list[dict], Any]],
        *, push: bool = True, max_retries: int = 5,
    ) -> Any: ...
    def ledger_close(
        self, project: Path, event: dict, docs: dict[str, str], *, push: bool = True
    ) -> None: ...
    def ensure_ledger(self, project: Path, *, push: bool = True) -> None: ...

    # reads
    def has_tickets(self, project: Path) -> bool: ...
    def list_refs(self, project: Path, escaped: list[str] | None = None) -> list[TicketRef]: ...
    def slug_at(self, project: Path, rev: str, number: str) -> str | None: ...
    def find(self, project: Path, ident: str) -> TicketRef | None: ...
    def ticket_dir(self, project: Path, ident: str) -> Path | None: ...
    def read(self, project: Path, ident: str, name: str) -> str | None: ...
    def read_at(self, project: Path, rev: str, slug: str, name: str) -> str | None: ...
    def documents(self, project: Path, slug: str, branch: str) -> dict[str, str]: ...
    def worktree_dir(self, project: Path, checkout: Path, slug: str) -> Path: ...

    # working copy
    def materialize_claim(
        self, project: Path, slug: str, stub: str, *, push: bool
    ) -> None: ...
    def discard_claim(self, project: Path, slug: str) -> None: ...
    def sync(self, project: Path, ident: str) -> tuple[str, ...] | None: ...
    def brief(self, project: Path, ident: str, name: str) -> str | None: ...

    # control state
    def control_get(self, project: Path, ident: str, key: str) -> str | None: ...
    def control_set(self, project: Path, ident: str, key: str, value: str) -> None: ...
    def control_delete(self, project: Path, ident: str, key: str) -> None: ...
    def set_status(
        self, project: Path, ident: str, status: str, *, push: bool = False
    ) -> str: ...

    # review records (ticket 0091): written by the review helper only
    def save_record(self, project: Path, directory: Path, slug: str, name: str) -> None: ...
    def unsaved_record(self, project: Path, branch: str, slug: str, name: str) -> bool: ...

    # persistence
    def publish(
        self, project: Path, ident: str, event: str, *, push: bool = False
    ) -> PublishResult: ...
    def fetch(self, project: Path, ident: str) -> FetchResult: ...
    def preflight(self, project: Path, ident: str, phase: str) -> list[str]: ...
    def approve(self, project: Path, ident: str) -> PublishResult: ...
    def verify_approval(self, project: Path, ident: str) -> list[str]: ...
    def invalidate_approval(self, project: Path, ident: str) -> None: ...
    def approval_drift(self, project: Path, ident: str) -> str: ...
    def drift_since(self, checkout: Path, directory: Path, commit: str) -> str: ...

    # lifecycle
    def close_stage(self, project: Path, slug: str, outcome: str) -> None: ...
    def close_finalize(self, project: Path, slug: str, outcome: str) -> None: ...
    def reopen(
        self, project: Path, slug: str, stub: str, *, delivered: bool, push: bool
    ) -> None: ...
    def import_member(self, project: Path, slug: str, rev: str) -> None: ...
    def archived_documents(self, project: Path, slug: str) -> tuple[dict[str, str], bool]: ...

    # guards
    def dirty_state(self, project: Path) -> list[str]: ...
    def staged_inflight(self, project: Path) -> list[str]: ...
    def classify_path(self, project: Path, path: str) -> str | None: ...
    def guard_push(self, repo: Path, args: tuple[str, ...]) -> None: ...
    def check_writable(self, project: Path) -> None: ...

    # migration
    def enumerate_closed(self, project: Path) -> list[ClosedTicket]: ...


#: Every operation a backend must implement to be registered as complete.
OPERATIONS = tuple(
    name for name, value in vars(TicketStorage).items()
    if callable(value) and not name.startswith("_")
)
