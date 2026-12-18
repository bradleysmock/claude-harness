"""Backend registry (ticket 0088).

`.harness.toml` in the main checkout names the backend (absent: `committed`). A
backend registered `complete=False`, or one that does not exist, blocks. Adding a
backend is a registry entry here; no command or flow document changes."""
from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from lib.storage import guard, mode
from lib.storage.base import (
    OPERATIONS,
    StorageConfigError,
    StorageError,
    StorageReadError,
    StorageRefused,
    TicketStorage,
)
from lib.storage.committed import CommittedStorage
from lib.storage.github import GitHubStorage
from lib.storage.local import LocalStorage

__all__ = [
    "StorageConfigError",
    "StorageError",
    "StorageReadError",
    "StorageRefused",
    "TicketStorage",
    "check_config",
    "get_backend",
    "guard_push",
    "register",
]

_REGISTRY: dict[str, tuple[Callable[[], TicketStorage], bool]] = {}


def register(name: str, factory: Callable[[], TicketStorage], *, complete: bool) -> None:
    _REGISTRY[name] = (factory, complete)


def is_complete(name: str) -> bool:
    entry = _REGISTRY.get(name)
    return entry is not None and entry[1]


def unregister(name: str) -> None:
    _REGISTRY.pop(name, None)


register("committed", CommittedStorage, complete=True)
register("local", LocalStorage, complete=True)
register("github", GitHubStorage, complete=True)


def check_config(project: Path) -> str:
    """The backend this clone uses, or raise `StorageConfigError`."""
    name = mode.resolve(guard.main_dir(project))
    entry = _REGISTRY.get(name)
    if entry is None:
        raise StorageConfigError(
            f"unknown ticket storage {name!r} in .harness.toml; "
            f"this version knows {sorted(_REGISTRY)}"
        )
    if not entry[1]:
        raise StorageConfigError(f"ticket storage {name!r} is not complete in this version")
    return name


def get_backend(project: Path) -> TicketStorage:
    """The backend for `project`'s repository. Fails closed on a bad setting."""
    factory, _complete = _REGISTRY[check_config(project)]
    backend = factory()
    missing = [op for op in OPERATIONS if not callable(getattr(backend, op, None))]
    if missing:
        raise StorageConfigError(f"ticket storage {backend.name!r} lacks {missing}")
    return backend


def guard_push(repo: Path, args: tuple[str, ...]) -> None:
    """Consulted by `lib.gitio.push` before every harness push."""
    get_backend(repo).guard_push(repo, args)
