"""Control records on the shared ledger branch (ticket 0090).

One JSON file per ticket, `control/<slug>.json`, changed only by
compare-and-set: the change function is applied to the record at the tip the
push will build on, and applied again if another writer gets there first.

A record holds: `key` (random, written into its issue's markers), `epoch`, `issue` (the one bound issue), `docs` (the manifest),
`closed` (the archive folder, or null),
`pending`, `obsolete` comment ids, `files` (control files, `status.md`
included), and `approval`."""
from __future__ import annotations

import json
import subprocess
import uuid
from collections.abc import Callable
from pathlib import Path

from lib import gitio
from lib.storage import guard
from lib.storage.base import StorageReadError, StorageRefused, check_ident

DIRECTORY = "control"
REPOSITORY = "_repository"


def _path(name: str) -> str:
    if name != REPOSITORY:
        check_ident(name)
    return f"{DIRECTORY}/{name}.json"


def empty(epoch: str) -> dict:
    return {
        "key": uuid.uuid4().hex, "epoch": epoch, "closed": None, "issue": None, "docs": {}, "pending": None,
        "obsolete": [], "files": {}, "approval": None,
    }


def fetch_strict(project: Path) -> None:
    """Refresh the records from origin, or raise: nothing is decided on a guess."""
    if not gitio.has_remote(project):
        raise StorageRefused("`github` ticket storage needs a git remote for its control records")
    if not gitio.fetch_ledger(project, timeout=guard.FETCH_TIMEOUT_SECONDS):
        raise StorageRefused("cannot fetch the ticket control records from origin")


def _ref(project: Path) -> str | None:
    try:
        return gitio.ledger_ref_name(project, gitio.has_remote(project))
    except gitio.LedgerReadError as exc:
        raise StorageReadError(str(exc)) from exc


def _load(text: bytes, name: str) -> dict:
    try:
        data = json.loads(text.decode("utf-8"))
    except ValueError as exc:
        raise StorageReadError(f"control record {name} is unreadable: {exc}") from exc
    if not isinstance(data, dict):
        raise StorageReadError(f"control record {name} is not an object")
    return data


def _at(project: Path, ref: str, name: str) -> dict | None:
    path = _path(name)
    listing = gitio.git(project, "ls-tree", "--full-tree", ref, "--", path, check=False)
    if listing.returncode != 0:
        raise StorageReadError(f"cannot list {ref}: {listing.stderr.strip()}")
    if not listing.stdout.strip():
        return None
    return _load(gitio.blob_bytes(project, f"{ref}:{path}"), name)


def read(project: Path, name: str) -> dict | None:
    """The record as last fetched. No network."""
    ref = _ref(project)
    return None if ref is None else _at(project, ref, name)


def read_all(project: Path) -> dict[str, dict]:
    """Every ticket's record as last fetched, in one git process."""
    ref = _ref(project)
    if ref is None:
        return {}
    listing = gitio.git(
        project, "ls-tree", "-r", "--full-tree", ref, "--", f"{DIRECTORY}/", check=False
    )
    if listing.returncode != 0:
        raise StorageReadError(f"cannot list {ref}: {listing.stderr.strip()}")
    names, shas = [], []
    for line in listing.stdout.splitlines():
        meta, _, path = line.partition("\t")
        name = path.removeprefix(f"{DIRECTORY}/").removesuffix(".json")
        if name != REPOSITORY and path.endswith(".json"):
            names.append(name)
            shas.append(meta.split()[2])
    if not shas:
        return {}
    batch = subprocess.run(
        ["git", "-C", str(project), "cat-file", "--batch"],
        input="".join(f"{s}\n" for s in shas).encode("ascii"), capture_output=True, check=False,
    )
    if batch.returncode != 0:
        raise StorageReadError("cannot read the control records")
    found, data, at = {}, batch.stdout, 0
    for name in names:
        end = data.index(b"\n", at)
        size = int(data[at:end].split()[2])
        found[name] = _load(data[end + 1:end + 1 + size], name)
        at = end + size + 2
    return found


def update(
    project: Path,
    name: str,
    change: Callable[[dict | None], dict | None],
    *,
    check: Callable[[list[dict]], None] | None = None,
    push_guard: gitio.PushGuard | None = None,
) -> dict | None:
    """Compare-and-set `name`. `change(current)` returns the new record (None
    deletes) or raises to abandon; `check(ledger records)` runs inside the same
    attempt, so a marker or epoch set meanwhile stops the write."""
    path = _path(name)

    def mutate(ledger: list[dict]):
        if check is not None:
            check(ledger)
        ref = _ref(project)
        current = None if ref is None else _at(project, ref, name)
        before = None if current is None else json.loads(json.dumps(current))
        new = change(current)
        if new == before:
            return None, new, ""
        content = None if new is None else json.dumps(new, sort_keys=True, indent=1) + "\n"
        return {path: content}, new, f"chore(harness-tickets): control {name}"

    try:
        return gitio.ledger_txn(project, mutate, guard=push_guard, max_retries=8)
    except gitio.LedgerReadError as exc:
        raise StorageReadError(str(exc)) from exc
