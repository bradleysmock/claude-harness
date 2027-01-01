"""Moving a project (or one clone) between ticket storage modes (tickets 0089, 0090).

Only closed tickets move: a run refuses while any ticket is in flight. A
project-wide run holds a marker on the shared ledger (which blocks every other
clone's writes), copies and verifies against the destination before removing
anything, and records a new mode epoch that other clones adopt. Steps are
re-runnable; `recover` settles a run whose clone was lost."""
from __future__ import annotations

import hashlib
import json
import re
import shutil
import uuid
from collections.abc import Iterable
from dataclasses import dataclass, field, replace
from pathlib import Path

from lib import gitio, settings
from lib.storage import codec, exclude, guard, layout, mode, push_guard, records, trust
from lib.storage.base import CLOSED_FOLDERS, ClosedTicket, StorageError
from lib.storage.committed import CommittedStorage, directory_tickets, ledger_archives
from lib.storage.gh import Gh
from lib.storage.github import ISSUE_DOCUMENTS, GitHubStorage, unknown_files
from lib.storage.local import LOCAL_LEDGER, LocalStorage

MODES = ("committed", "local", "github")
JOURNAL = ".harness/migration.json"
LOG = ".harness/migration-log.jsonl"
ARCHIVE = "archive"
_KNOWN_FILES = {".keep", ".gitkeep", ".active", ".ticket.lock", "NEXT_TICKET"}
_TERMINAL = ("delivered", "cancelled", "abandoned")
NOTE_VERSION = "Every clone needs this harness version before it can use the project again."
NOTE_LEAVE_LOCAL = (
    "Tickets held locally by other clones are NOT copied; each such clone adds its own "
    "later with --import-local."
)
GITHUB_WARNING = (
    "Ticket documents are stored in GitHub issues, which keep their history. Titles, the "
    "owner email, and control records (gate findings included) are pushed to the "
    "`harness-tickets` branch of origin. A repository made public later exposes all of it."
)
_ORIGIN = re.compile(r"(?:ssh://)?(?:[^@/]+@)?(?:https://)?([^/:]+)[:/]([^/]+/[^/]+?)(?:\.git)?/?")


class MigrationError(StorageError):
    """A refused or failed migration; sources are intact."""


@dataclass
class Report:
    lines: list[str] = field(default_factory=list)
    applied: bool = False

    def say(self, line: str) -> None:
        self.lines.append(line)


def _no_guard(repo: Path, args: tuple[str, ...]) -> None:
    """For the migration's own pushes into `committed`, which publish tickets on purpose."""


# ── state ─────────────────────────────────────────────────────────────────

def _log(main: Path, number: str, paths: list[str], action: str) -> None:
    path = main / LOG
    path.parent.mkdir(parents=True, exist_ok=True)
    entry = {"number": number, "paths": paths, "action": action, "ts": gitio.now()}
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(entry) + "\n")


def _owner(main: Path) -> str:
    email = gitio.git(main, "config", "user.email", check=False).stdout.strip()
    return f"{email}:{hashlib.sha256(str(main).encode()).hexdigest()[:8]}"


def _shared_events(main: Path) -> list[dict]:
    if gitio.has_remote(main) and not gitio.fetch_ledger(main):
        raise MigrationError("cannot fetch the shared ledger; migration needs the remote")
    return gitio.ledger_read(main)


def _marker(records: list[dict]) -> dict | None:
    if not guard.marker_is_set(records):
        return None
    return [r for r in records if r.get("event") == guard.MARKER_EVENT][-1]


def _append_shared(main: Path, events: list[dict], push_guard_fn: gitio.PushGuard) -> None:
    gitio.ledger_append(main, lambda records: (events, None), guard=push_guard_fn)


def _set_marker(main: Path, to: str, run: str, kind: str, source: dict) -> None:
    def build(records: list[dict]) -> tuple[list[dict], None]:
        if guard.marker_is_set(records):
            raise MigrationError("another migration took the marker first")
        event = {
            "event": guard.MARKER_EVENT, "state": "set", "owner": _owner(main),
            "to": to, "run": run, "kind": kind, "ts": gitio.now(), **source,
        }
        return [event], None

    gitio.ledger_append(main, build, guard=_no_guard)


def _journal(main: Path) -> dict:
    path = main / JOURNAL
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise MigrationError(f"unreadable {path}: {exc}") from exc
    return data if isinstance(data, dict) else {}


def _clear_marker(main: Path) -> None:
    if guard.marker_is_set(gitio.ledger_read(main)):
        _append_shared(main, [{"event": guard.MARKER_EVENT, "state": "cleared"}], _no_guard)


def _open_numbers(records: list[dict]) -> list[int]:
    open_numbers: set[int] = set()
    for record in records:
        kind, number = record.get("event"), record.get("number")
        if not isinstance(number, int):
            continue
        if kind in ("claim", "reopened"):
            open_numbers.add(number)
        elif kind in _TERMINAL:
            open_numbers.discard(number)
    return sorted(open_numbers)


# ── refusals ──────────────────────────────────────────────────────────────

def _unrecognized(main: Path) -> list[str]:
    root = layout.tickets_root(main)
    odd: list[str] = []
    for child in sorted(root.iterdir()) if root.is_dir() else []:
        name = child.name
        known = (
            name.startswith("_")
            or name in _KNOWN_FILES
            or name.startswith(".ticket.lock.stale-")
            or (child.is_dir() and name in (layout.COMPLETED, layout.LOCAL, layout.GITHUB))
        )
        if not known:
            odd.append(f"{layout.TICKETS_DIR}/{name}")
    completed = layout.completed_root(main)
    for child in sorted(completed.iterdir()) if completed.is_dir() else []:
        if child.name not in _KNOWN_FILES and not (child.is_dir() and child.name[:4].isdigit()):
            odd.append(f"{layout.TICKETS_DIR}/{layout.COMPLETED}/{child.name}")
    return odd


def _off_main(main: Path) -> str:
    branch = gitio.git(main, "rev-parse", "--abbrev-ref", "HEAD").stdout.strip()
    return "" if branch == "main" else f"the main checkout is on {branch!r}, not main"


def _require_main(main: Path) -> None:
    """Every run commits and pushes `main`, resumed and recovered ones included."""
    problem = _off_main(main)
    if problem:
        raise MigrationError(problem)


def _main_differs(main: Path) -> str:
    problem = _off_main(main)
    if problem:
        return problem
    if not gitio.has_remote(main):
        return ""
    if gitio.git(main, "fetch", "-q", "origin", "main", check=False).returncode != 0:
        return "cannot fetch origin/main"
    head = gitio.git(main, "rev-parse", "HEAD").stdout.strip()
    remote = gitio.git(main, "rev-parse", "FETCH_HEAD").stdout.strip()
    return "" if head == remote else "main differs from origin/main"


def _refusals(main: Path, records: list[dict], *, shared_state: bool) -> list[str]:
    refusals: list[str] = []
    flying = _open_numbers(records)
    if flying:
        refusals.append(
            "tickets are in flight: " + ", ".join(f"{n:04d}" for n in flying)
        )
    if gitio.git(main, "status", "--porcelain", "--untracked-files=no").stdout.strip():
        refusals.append("the main checkout has uncommitted changes")
    if gitio.git(
        main, "ls-files", "--others", "--", f"{layout.TICKETS_DIR}/{layout.COMPLETED}/"
    ).stdout.strip():
        refusals.append("untracked files under the completed archive")
    odd = _unrecognized(main)
    if odd:
        refusals.append("unrecognized or in-flight files: " + ", ".join(odd))
    if shared_state:
        differs = _main_differs(main)
        if differs:
            refusals.append(differs)
    return refusals


def _collisions(
    sources: list[ClosedTicket],
    existing: list[ClosedTicket],
    foreign: set[str] | None = None,
) -> tuple[list[ClosedTicket], list[ClosedTicket]]:
    """Split `sources` into what can move and what shares a number. A ticket the
    destination already holds byte for byte can move (it is already there).
    `foreign` numbers belong to someone else's claim."""
    held = {(t.folder, t.slug): t.files for t in existing}
    pending = [t for t in sources if held.get((t.folder, t.slug)) != t.files]
    counts: dict[str, int] = {}
    for item in [*pending, *existing]:
        counts[item.number] = counts.get(item.number, 0) + 1
    colliding = [
        t for t in sources
        if t.number in (foreign or set()) or (t in pending and counts[t.number] > 1)
    ]
    return [t for t in sources if t not in colliding], colliding


def _foreign_numbers(shared: list[dict], local: list[dict]) -> set[str]:
    """Numbers whose shared claim is not the very claim this clone knows: the same
    slug claimed by someone else is still someone else's ticket."""
    known = {gitio.dump_line(r) for r in local if r.get("event") == "claim"}
    return {
        f"{r['number']:04d}"
        for r in shared
        if r.get("event") == "claim"
        and isinstance(r.get("number"), int)
        and gitio.dump_line(r) not in known
    }


# ── file operations ───────────────────────────────────────────────────────

def _discard(directory: Path) -> None:
    """Remove a ticket directory so that it is either whole or gone."""
    if not directory.exists():
        return
    trash = directory.with_name(f".trash-{directory.name}")
    shutil.rmtree(trash, ignore_errors=True)
    directory.rename(trash)
    shutil.rmtree(trash, ignore_errors=True)


def _is_copy(directory: Path, item: ClosedTicket) -> bool:
    """Every file under `directory` is `item`'s file, whole or cut short by an
    interrupted write, and nothing else is there."""
    for path in directory.rglob("*"):
        if path.is_symlink():
            return False
        if path.is_file():
            source = item.files.get(path.relative_to(directory).as_posix())
            if source is None or not source.startswith(path.read_bytes()):
                return False
    return True


def _remove_copied(root: Path, items: list[ClosedTicket]) -> list[Path]:
    """Delete, under `root`, exactly the files identical to a verified item, then
    any directory left empty. Returns what remains."""
    for item in items:
        if item.folder != "completed":
            continue
        for rel, content in item.files.items():
            path = root / item.slug / rel
            if path.is_file() and not path.is_symlink() and path.read_bytes() == content:
                path.unlink()
    for path in sorted(root.rglob("*"), reverse=True) if root.is_dir() else []:
        if path.is_dir() and not any(path.iterdir()):
            path.rmdir()
    left = [p for p in root.rglob("*") if p.is_file()] if root.is_dir() else []
    if root.is_dir() and not any(root.iterdir()):
        root.rmdir()
    return left


def _write(base: Path, item: ClosedTicket) -> Path:
    parent = base / item.folder
    parent.mkdir(parents=True, exist_ok=True)
    staging = parent / f".tmp-{item.slug}"
    shutil.rmtree(staging, ignore_errors=True)
    staging.mkdir()
    for rel, content in item.files.items():
        target = staging / rel
        if ".." in Path(rel).parts or not target.resolve().is_relative_to(staging.resolve()):
            raise MigrationError(f"unsafe ticket path {rel!r} in {item.slug}")
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content)
    directory = parent / item.slug
    _discard(directory)
    staging.rename(directory)
    return directory


def _matches(base: Path, item: ClosedTicket) -> bool:
    try:
        _verify_files(base, [item])
    except MigrationError:
        return False
    return True


def _verify_files(base: Path, items: Iterable[ClosedTicket]) -> None:
    for item in items:
        for rel, content in item.files.items():
            path = base / item.folder / item.slug / rel
            if not path.is_file() or path.read_bytes() != content:
                raise MigrationError(f"verification failed: {path} does not match its source")


def _archive_slot(base: Path, item: ClosedTicket) -> tuple[Path, bool]:
    """Where `item` goes in the archive, and whether it is already there. An
    entry with other content is left alone: it may be that ticket's only copy."""
    suffix = 1
    while True:
        name = item.slug if suffix == 1 else f"{item.slug}.{suffix}"
        target = base / item.folder / name
        if not target.exists():
            return target, False
        if _matches(base, replace(item, slug=name)):
            return target, True
        suffix += 1


def _archive_colliding(main: Path, items: list[ClosedTicket], report: Report) -> None:
    base = layout.local_root(main) / ARCHIVE
    for item in items:
        target, present = _archive_slot(base, item)
        stored = replace(item, slug=target.name)
        if not present:
            _write(base, stored)
            for path in target.rglob("*"):
                if path.is_file():
                    path.chmod(0o444)
        _verify_files(base, [stored])
        _log(main, item.number, [str(target)], "left-colliding")
        report.say(f"colliding ticket {item.number} ({item.slug}) moved to read-only {target}")


def _merge_local_events(main: Path, events: list[dict]) -> None:
    wanted = [r for r in events if r.get("event") in ("claim", "reopened", "branch", *_TERMINAL)]

    def build(records: list[dict]) -> tuple[list[dict], None]:
        seen = {gitio.dump_line(r) for r in records}
        return [r for r in wanted if gitio.dump_line(r) not in seen], None

    gitio.ledger_append(main, build, push=False, ledger=LOCAL_LEDGER)


def _publish_archives(main: Path, items: list[ClosedTicket], events: list[dict]) -> None:
    """Add the moved tickets' cancelled/abandoned archives and missing events to
    the shared ledger, in their original order."""
    moved = {int(item.number) for item in items}

    def mutate(records: list[dict]):
        updates: dict[str, str | bytes | None] = {
            f"{item.folder}/{item.slug}/{rel}": content
            for item in items
            if item.folder != "completed"
            for rel, content in item.files.items()
        }
        known = {gitio.dump_line(r) for r in records}
        added = [
            r for r in events
            if r.get("number") in moved
            and r.get("event") in ("claim", "reopened", "branch", *_TERMINAL)
            and gitio.dump_line(r) not in known
        ]
        if added:
            updates[gitio.LEDGER_FILE] = "".join(gitio.dump_line(r) for r in records + added)
        return updates, None, "chore(harness-tickets): migrate archives"

    gitio.ledger_txn(main, mutate, guard=_no_guard)


_REMOVAL = "chore(harness-tickets): migrate: remove archives"


def _remove_archives(main: Path, items: list[ClosedTicket], run: str) -> None:
    """Drop exactly the verified tickets' files from the shared ledger's tip,
    once the run's commit is proven to be on the remote."""
    if not _on_origin(main, run):
        raise MigrationError("the migration commit is not on the remote; nothing was removed")
    updates: dict[str, str | bytes | None] = {
        f"{item.folder}/{item.slug}/{rel}": None
        for item in items
        if item.folder != "completed"
        for rel in item.files
    }

    def mutate(records: list[dict]):
        return dict(updates), None, f"{_REMOVAL} {run}"

    if updates:
        gitio.ledger_txn(main, mutate, guard=_no_guard)


# ── the main-branch commit ────────────────────────────────────────────────

def _on_origin(main: Path, epoch: str) -> str:
    """The pushed migration commit for `epoch`, or ""."""
    ref = "origin/main" if gitio.has_remote(main) else "main"
    return gitio.git(
        main, "log", "-1", "--format=%H", "--fixed-strings",
        f"--grep={push_guard.MIGRATION_TRAILER} {epoch}", ref,
    ).stdout.strip()


def _trailer(run: str) -> str:
    return f"{push_guard.MIGRATION_TRAILER} {run}"


def _head_is_run(main: Path, run: str) -> bool:
    return _trailer(run) in gitio.git(main, "log", "-1", "--format=%B").stdout


def _commit_and_push(
    main: Path, to: str, run: str, paths: list[str], guard_fn: gitio.PushGuard,
    *, switch: bool = True, extra: dict[str, str] | None = None,
) -> None:
    """One `main` commit holding the file move and, on a switch, the new setting.
    A rejected push resets only that commit and raises."""
    if gitio.has_remote(main):
        gitio.git(main, "fetch", "-q", "origin", "main")
        if _on_origin(main, run):
            return
    # A run that died between committing and pushing already has the commit.
    if not _head_is_run(main, run):
        if switch:
            settings.set_table_keys(
                main / settings.SETTINGS_FILE, "tickets",
                {"storage": to, "epoch": run, **(extra or {})},
            )
            gitio.git(main, "add", "--", settings.SETTINGS_FILE)
        if paths:
            gitio.git(main, "add", "-A", "-f", "--", *paths)
        owned = [*paths, *([settings.SETTINGS_FILE] if switch else [])]
        completed = f"{layout.TICKETS_DIR}/{layout.COMPLETED}"
        if switch and gitio.git(main, "diff", "--cached", "--name-only", "--", completed).stdout:
            owned.append(completed)
        owned = list(dict.fromkeys(owned))
        if gitio.git(main, "diff", "--cached", "--quiet", "--", *owned, check=False).returncode == 0:
            return  # already committed and delivered earlier
        verb = "migrate to" if switch else "import local tickets into"
        gitio.commit(
            main, f"chore(ticket-storage): {verb} {to}\n\n{_trailer(run)}", "--", *owned
        )
    if not gitio.has_remote(main):
        return
    if gitio.push(main, "origin", "main", guard=guard_fn).returncode != 0:
        gitio.git(main, "reset", "--keep", "HEAD~1")
        raise MigrationError("the migration commit was rejected and has been undone")


def _committed_locally(main: Path, run: str) -> bool:
    return bool(
        gitio.git(
            main, "log", "-1", "--format=%H", "--fixed-strings", f"--grep={_trailer(run)}", "HEAD"
        ).stdout.strip()
    )


def _settings_written_by(main: Path, to: str, run: str, extra: dict[str, str]) -> bool:
    """True when `.harness.toml` differs from HEAD by exactly this run's change."""
    path = main / settings.SETTINGS_FILE
    if not path.exists():
        return False
    head = gitio.git(main, "show", f"HEAD:./{settings.SETTINGS_FILE}", check=False)
    try:
        current = settings.tomllib.loads(path.read_text(encoding="utf-8"))
        before = settings.tomllib.loads(head.stdout if head.returncode == 0 else "")
    except settings.tomllib.TOMLDecodeError:
        return False
    if current.pop("tickets", None) != {"storage": to, "epoch": run, **extra}:
        return False
    before.pop("tickets", None)
    return current == before


def _restore_uncommitted(main: Path, to: str, run: str, source: dict | None = None) -> None:
    """Undo what an interrupted run changed in the working tree before its commit
    existed, and nothing else: an edit made since stays, and is then refused."""
    if _committed_locally(main, run):
        return
    completed = f"{layout.TICKETS_DIR}/{layout.COMPLETED}"
    source = source or {"from": "local" if to == "committed" else "committed"}
    extra = _identity_keys(source) if to == "github" else {}
    if _settings_written_by(main, to, run, extra):
        gitio.git(main, "reset", "-q", "HEAD", "--", settings.SETTINGS_FILE, check=False)
        if gitio.git(main, "ls-tree", "HEAD", "--", settings.SETTINGS_FILE).stdout.strip():
            gitio.git(main, "checkout", "-q", "HEAD", "--", settings.SETTINGS_FILE)
        else:
            (main / settings.SETTINGS_FILE).unlink()
    gitio.git(main, "reset", "-q", "HEAD", "--", completed, check=False)
    # Bringing a deleted file back never destroys anything.
    deleted = [
        path for path in gitio.git(main, "ls-files", "-z", "--deleted", "--", completed)
        .stdout.split("\0") if path
    ]
    if deleted:
        gitio.git(main, "checkout", "-q", "HEAD", "--", *deleted)
    if to != "committed":
        return
    sources = {
        t.slug: t for t in _source_backend(source).enumerate_closed(main) if t.folder == "completed"
    }
    root = layout.completed_root(main)
    for child in list(root.iterdir()) if root.is_dir() else []:
        item = sources.get(child.name.removeprefix(".tmp-").removeprefix(".trash-"))
        tracked = gitio.git(main, "ls-files", "--", f"{completed}/{child.name}").stdout.strip()
        if child.is_dir() and item is not None and not tracked and _is_copy(child, item):
            shutil.rmtree(child)


def _verify_pushed(main: Path, items: list[ClosedTicket]) -> None:
    ref = "origin/main" if gitio.has_remote(main) else "main"
    ledger = gitio.ledger_ref_name(main, gitio.has_remote(main))
    for item in items:
        for rel, content in item.files.items():
            spec = (
                f"{ref}:./{layout.TICKETS_DIR}/{layout.COMPLETED}/{item.slug}/{rel}"
                if item.folder == "completed"
                else f"{ledger}:{item.folder}/{item.slug}/{rel}"
            )
            if gitio.blob_bytes(main, spec) != content:
                raise MigrationError(f"verification failed: {spec} does not match its source")


# ── github ────────────────────────────────────────────────────────────────

def _identity_keys(source: dict) -> dict[str, str]:
    return {"host": source["host"], "repo": source["repo"]}


def _store(source: dict, epoch: str) -> GitHubStorage:
    return GitHubStorage((source["host"], source["repo"]), epoch, migrating=True)


def _source_backend(source: dict):
    """The backend a run is moving tickets out of."""
    if source["from"] == "github":
        return _store(source, source["from_epoch"])
    return LocalStorage() if source["from"] == "local" else CommittedStorage()


def _github_target(
    main: Path, repo: str | None, host: str | None, confirm_public: bool, report: Report
) -> dict[str, str]:
    """The repository to move into, once its visibility is known and accepted."""
    if not repo:
        raise MigrationError("name the issue repository with --repo owner/name")
    if not gitio.has_remote(main):
        raise MigrationError("`github` storage needs a git remote for its control records")
    host = host or "github.com"
    checked = {(host, repo)}
    url = gitio.git(main, "remote", "get-url", "origin", check=False).stdout.strip()
    origin = _ORIGIN.fullmatch(url)
    if origin and origin[1] == host:
        checked.add((origin[1], origin[2]))
    elif not confirm_public:
        raise MigrationError(
            "the visibility of origin, where control records are pushed, cannot be checked "
            "(it is not a plain URL on this host); pass --confirm-public to accept that"
        )
    else:
        report.say("origin's visibility was not checked (accepted with --confirm-public)")
    for where, name in sorted(checked):
        client = Gh(where, name)
        if name == repo and not client.repository().get("has_issues"):
            raise MigrationError(f"{name} has issues turned off")
        seen = client.visibility()
        report.say(f"{name} is {seen}")
        if seen != "private" and not confirm_public:
            raise MigrationError(
                f"{name} is {seen}: tickets and gate findings would be readable beyond the "
                "team; pass --confirm-public to accept that"
            )
    report.say(GITHUB_WARNING)
    return {"host": host, "repo": repo}


def _record_repository(main: Path, source: dict) -> None:
    wanted = _identity_keys(source)
    records.update(main, records.REPOSITORY, lambda current: wanted, push_guard=_no_guard)


def _unstorable(items: list[ClosedTicket]) -> list[str]:
    """Why `github` storage cannot hold some of `items` unaltered."""
    problems = []
    for item in items:
        odd = unknown_files(item.files)
        if odd:
            problems.append(f"{item.slug} holds files with no place on an issue: {', '.join(odd)}")
        for name, data in item.files.items():
            try:
                codec.decode(f"{item.slug}/{name}", data)
            except StorageError as exc:
                problems.append(str(exc))
    return problems


def _publish_github(main: Path, store: GitHubStorage, items: list[ClosedTicket]) -> None:
    """Give each closed ticket a record and a closed issue, then prove both hold
    its files (line endings normalized). Safe to run again."""
    exclude.add(main, layout.GITHUB)
    epoch = store.epoch(main)
    client = store.client(main)
    for item in items:
        texts = {n: codec.decode(n, data) for n, data in item.files.items()}
        documents = {n: t for n, t in texts.items() if n in ISSUE_DOCUMENTS}
        controls = {n: t for n, t in texts.items() if n not in ISSUE_DOCUMENTS}

        def create(current: dict | None, controls: dict = controls, ticket: ClosedTicket = item) -> dict:
            if current is None or current.get("epoch") != epoch:
                made = records.empty(epoch)
                made["files"], made["closed"] = dict(controls), ticket.folder
                return made
            if current["files"] != controls:
                raise MigrationError(f"{ticket.slug} already exists on `github` with other content")
            return current

        store._store(main, item.slug, create)
        record = store._ensure_issue(main, item.slug, client)
        stale = {
            n: t for n, t in documents.items()
            if record["docs"].get(n, {}).get("digest") != codec.digest(t)
        }
        if stale:
            stopped = store.push_documents(main, item.slug, stale)
            if stopped:
                raise MigrationError(f"{item.slug}: {stopped}")
        reason = "completed" if item.folder == "completed" else "not_planned"
        client.update_issue(record["issue"], state="closed", state_reason=reason)
        _verify_github(main, store, client, item, texts)
        directory = store._directory(main, item.slug)
        for name, text in texts.items():
            (directory / name).write_text(codec.newlines(text), encoding="utf-8", newline="")
        store._save_base(
            main, item.slug, {n: codec.digest(t) for n, t in texts.items() if n != "status.md"}
        )


def _verify_github(
    main: Path, store: GitHubStorage, client: Gh, item: ClosedTicket, texts: dict[str, str]
) -> None:
    record = store._record(main, item.slug)
    held, problems = trust.assemble(client, record, client.issue(record["issue"]), item.slug)
    wrong = [
        name for name, text in texts.items()
        if (held.get(name) != codec.newlines(text) if name in ISSUE_DOCUMENTS
            else record["files"].get(name) != text)
    ]
    if problems or wrong:
        raise MigrationError(f"verification failed for {item.slug}: {problems or wrong}")


def _merge_shared_events(main: Path, items: list[ClosedTicket], events: list[dict]) -> None:
    moved = {int(item.number) for item in items}

    def build(shared: list[dict]) -> tuple[list[dict], None]:
        known = {gitio.dump_line(r) for r in shared}
        return [
            r for r in events
            if r.get("number") in moved
            and r.get("event") in ("claim", "reopened", "branch", *_TERMINAL)
            and gitio.dump_line(r) not in known
        ], None

    gitio.ledger_append(main, build, guard=_no_guard)


def _remove_completed(main: Path, items: list[ClosedTicket], report: Report) -> None:
    """Take the copied tickets out of the committed archive."""
    completed = layout.completed_root(main)
    if completed.is_dir():
        rel = f"{layout.TICKETS_DIR}/{layout.COMPLETED}"
        if gitio.git(main, "ls-files", "--", rel).stdout.strip():
            gitio.git(main, "rm", "-r", "-q", "--", rel)
    for left in _remove_copied(completed, items):
        report.say(f"left in place (not a migrated copy): {left}")


def _to_github(main: Path, items: list[ClosedTicket], events: list[dict], run: str,
               colliding: list[ClosedTicket], report: Report, source: dict) -> None:
    store = _store(source, run)
    _record_repository(main, source)
    if colliding:
        exclude.add(main)
        exclude.verify(main)
        _archive_colliding(main, colliding, report)
    _publish_github(main, store, items)
    if source["from"] == "local":
        _merge_shared_events(main, items, events)
    else:
        _remove_completed(main, [*items, *colliding], report)
    try:
        _commit_and_push(
            main, "github", run, [], push_guard.check, extra=_identity_keys(source)
        )
    except MigrationError:
        _clear_marker(main)
        raise
    if source["from"] == "committed":
        _remove_archives(main, [*items, *colliding], run)


# ── project-wide directions ───────────────────────────────────────────────

def _to_local(main: Path, items: list[ClosedTicket], events: list[dict], run: str,
              colliding: list[ClosedTicket], report: Report, source: dict) -> None:
    exclude.add(main)
    exclude.verify(main)
    root = layout.local_root(main)
    for item in items:
        if not _matches(root, item):
            _write(root, item)
    _archive_colliding(main, colliding, report)
    # Every source is checked at the destination before anything is removed.
    _verify_files(root, items)
    _merge_local_events(main, events)
    if source["from"] == "committed":
        _remove_completed(main, [*items, *colliding], report)
    try:
        _commit_and_push(main, "local", run, [], push_guard.check)
    except MigrationError:
        _clear_marker(main)
        raise
    if source["from"] == "committed":
        _remove_archives(main, [*items, *colliding], run)


def _move_into_committed(main: Path, items: list[ClosedTicket], events: list[dict], run: str,
                         *, switch: bool) -> None:
    """Publish `items` to the shared ledger and `main`, then prove each one is at
    the pushed destination. Driven by the sources, never by what the working tree
    happens to hold already."""
    _publish_archives(main, items, events)
    _verify_pushed(main, [i for i in items if i.folder != "completed"])
    delivered = [i for i in items if i.folder == "completed"]
    base = layout.tickets_root(main)
    paths = []
    created: list[Path] = []
    for item in delivered:
        if not _matches(base, item):
            existed = (base / item.folder / item.slug).exists()
            _write(base, item)
            if not existed:
                created.append(base / item.folder / item.slug)
        paths.append(f"{layout.TICKETS_DIR}/{layout.COMPLETED}/{item.slug}")
    try:
        if switch or paths:
            _commit_and_push(main, "committed", run, paths, _no_guard, switch=switch)
    except MigrationError:
        for directory in created:
            shutil.rmtree(directory, ignore_errors=True)
        _clear_marker(main)
        raise
    _verify_pushed(main, delivered)


def _remove_local_sources(main: Path, items: list[ClosedTicket]) -> None:
    root = layout.local_root(main)
    for item in items:
        _discard(root / item.folder / item.slug)


def _current(main: Path) -> tuple[str, settings.TicketSettings, str | None]:
    try:
        project = settings.load_ticket_settings(main)
        override = settings.load_ticket_override(main)
    except settings.SettingsError as exc:
        raise MigrationError(str(exc)) from exc
    return override or project.storage, project, override


def _plan(
    main: Path, to: str, source: dict
) -> tuple[list[ClosedTicket], list[ClosedTicket], list[dict]]:
    """(movable sources, colliding sources, source events), read now."""
    shared = gitio.ledger_read(main)
    local = source["from"] == "local"
    events = gitio.ledger_read(main, LOCAL_LEDGER) if local else shared
    foreign = _foreign_numbers(shared, events) if local else None
    # An issue destination is checked ticket by ticket as it is written.
    existing = [] if to == "github" else (
        LocalStorage() if to == "local" else CommittedStorage()
    ).enumerate_closed(main)
    items, colliding = _collisions(
        _source_backend(source).enumerate_closed(main), existing, foreign
    )
    return items, colliding, events


def _unfinished_closes(main: Path, source: dict, events: list[dict]) -> list[str]:
    """Tickets the ledger calls closed whose record is still open: migrating now
    would leave them behind."""
    open_numbers = set(_open_numbers(events))
    stuck = sorted(
        slug[:4] for slug, record in _source_backend(source)._live(main).items()
        if record["closed"] is None and int(slug[:4]) not in open_numbers
    )
    if not stuck:
        return []
    return [
        f"the close of {', '.join(stuck)} is not finished: run the command that closed it "
        "again (cancel, abandon, or deliver-publish); after an interrupted reopen, remove "
        "the ticket branch and reopen again"
    ]


def _plan_refusals(
    main: Path, to: str, events: list[dict], items: list[ClosedTicket],
    colliding: list[ClosedTicket], source: dict, *, leave_colliding: bool
) -> list[str]:
    refusals = _refusals(main, events, shared_state=True)
    if source["from"] == "github":
        refusals += _unfinished_closes(main, source, events)
    settings_path = main / settings.SETTINGS_FILE
    if settings_path.exists() and not gitio.git(main, "ls-files", "--", settings.SETTINGS_FILE).stdout:
        refusals.append(f"{settings.SETTINGS_FILE} is not committed")
    if colliding and not leave_colliding:
        numbers = ", ".join(sorted({f"{t.number} ({t.slug})" for t in colliding}))
        refusals.append(
            f"duplicate ticket numbers: {numbers} (use --leave-colliding to set them aside)"
        )
    if to == "github":
        refusals += _unstorable(items)
    return refusals


def migrate(
    project_dir: Path,
    to: str,
    *,
    apply: bool = False,
    this_clone: bool = False,
    leave_colliding: bool = False,
    import_local: bool = False,
    confirm: bool = False,
    repo: str | None = None,
    host: str | None = None,
    confirm_public: bool = False,
) -> Report:
    """Plan (and with `apply`, perform) a migration to `to`."""
    _check_mode(to)
    main = guard.main_dir(project_dir)
    current, project, override = _current(main)
    if this_clone:
        return _this_clone(main, to, current, project, override, apply=apply, confirm=confirm)
    if import_local:
        if to not in ("committed", "github") or project.storage != to:
            raise MigrationError(
                "--import-local adds local tickets to a `committed` project (or `github`)"
            )
    elif override:
        raise MigrationError("this clone has a local override; remove it with --this-clone first")
    kind = "import" if import_local else "switch"

    marker = _marker(_shared_events(main))
    # Only the clone whose journal holds the marker's run id may resume it.
    resuming = (
        marker is not None
        and _journal(main).get("run") == marker.get("run")
        and (marker.get("to"), marker.get("kind")) == (to, kind)
    )
    if marker is not None and not resuming:
        raise MigrationError(
            f"a migration is already running (owner {marker.get('owner')}); "
            "its owner re-runs it, or any clone uses --recover --confirm"
        )
    if not resuming and not import_local and project.storage == to:
        raise MigrationError(f"the project is already in `{to}` mode")

    report = Report()
    if marker is not None:
        source = {k: marker.get(k) for k in ("from", "from_epoch", "host", "repo")}
        source["from"] = source["from"] or ("committed" if to == "local" else "local")
    else:
        source = {
            "from": "local" if import_local else project.storage,
            "from_epoch": project.epoch or "0",
            "host": project.host,
            "repo": project.repo,
        }
        if to == "github" and not import_local:
            source.update(_github_target(main, repo, host, confirm_public, report))
    source = {k: v for k, v in source.items() if v is not None}
    if to == "github" and (import_local or marker is not None):
        # An import and a resumed run publish too: visibility may have changed.
        _github_target(main, source["repo"], source["host"], confirm_public, report)
    items, colliding, events = _plan(main, to, source)
    report.say(f"migrate to {to}: {len(items)} closed ticket(s) to move")
    report.say(NOTE_VERSION)
    leaving_local = source["from"] == "local" and not import_local
    if leaving_local:
        report.say(NOTE_LEAVE_LOCAL)
    if source["from"] == "github":
        report.say("The issues and control records stay on GitHub with their history.")
    for item in colliding:
        report.say(f"colliding number {item.number}: {item.folder}/{item.slug}")
    if resuming and apply:
        _require_main(main)
    refusals = (
        [] if resuming
        else _plan_refusals(main, to, events, items, colliding, source, leave_colliding=leave_colliding)
    )
    if not apply:
        report.lines += [f"would refuse: {r}" for r in refusals]
        report.say("dry run: nothing changed (pass --apply)")
        return report
    if leaving_local and not confirm:
        refusals.append(f"{NOTE_LEAVE_LOCAL} Pass --confirm to accept that.")
    if refusals:
        for item in colliding:
            _log(main, item.number, [f"{item.folder}/{item.slug}"], "refused-duplicate")
        for refusal in refusals:
            _log(main, "-", [], f"refused: {refusal}")
        raise MigrationError("; ".join(refusals))

    run = str(marker["run"]) if marker is not None else uuid.uuid4().hex
    journal = main / JOURNAL
    journal.parent.mkdir(parents=True, exist_ok=True)
    journal.write_text(json.dumps({"to": to, "run": run, "kind": kind}) + "\n", encoding="utf-8")
    if resuming:
        _restore_uncommitted(main, to, run, source)
        items, colliding, events = _plan(main, to, source)
        if not _committed_locally(main, run):
            # No commit yet: everything must hold as it did for a fresh run.
            again = _plan_refusals(
                main, to, events, items, colliding, source, leave_colliding=leave_colliding
            )
            if again:
                raise MigrationError("cannot resume: " + "; ".join(again))
    else:
        _set_marker(main, to, run, kind, source)
        # Read again now that the marker stops other clones writing.
        items, colliding, events = _plan(main, to, source)
        again = _plan_refusals(
            main, to, events, items, colliding, source, leave_colliding=leave_colliding
        )
        if again:
            _clear_marker(main)
            journal.unlink(missing_ok=True)
            raise MigrationError("; ".join(again))

    epoch = (project.epoch or "0") if import_local else run
    if to == "local":
        _to_local(main, items, events, run, colliding, report, source)
    elif to == "committed":
        _archive_colliding(main, colliding, report)
        _move_into_committed(main, items, events, run, switch=not import_local)
    elif import_local:
        _archive_colliding(main, colliding, report)
        _publish_github(main, _store(source, epoch), items)
        _merge_shared_events(main, items, events)
    else:
        _to_github(main, items, events, run, colliding, report, source)

    if not import_local:
        _append_shared(main, [{"event": guard.EPOCH_EVENT, "epoch": run}], _no_guard)
    if source["from"] == "local":
        _remove_local_sources(main, [*items, *colliding])
    mode.write_state(main, mode.State(to, project.epoch if import_local else run))
    if not import_local:
        (main / guard.SEEN_FILE).write_text(f"{run}\n", encoding="utf-8")
    _clear_marker(main)
    journal.unlink(missing_ok=True)
    for item in items:
        _log(main, item.number, [f"{item.folder}/{item.slug}"], f"migrated-to-{to}")
    report.say("migration complete")
    report.applied = True
    return report


def _check_mode(to: str) -> None:
    """Only a complete backend can be selected or migrated to."""
    from lib import storage  # the registry imports this module's package

    if to not in MODES or not storage.is_complete(to):
        raise MigrationError(f"unknown mode {to!r}; expected a complete one of {MODES}")


# ── one clone ─────────────────────────────────────────────────────────────

def _this_clone(
    main: Path, to: str, current: str, project: settings.TicketSettings,
    override: str | None, *, apply: bool, confirm: bool,
) -> Report:
    """Into or out of the per-clone override. Holds the repository-wide claim lock; writes no
    marker or epoch and removes nothing shared."""
    from lib import ticket  # the claim lock lives there; ticket imports storage

    if project.storage not in ("committed", "github"):
        raise MigrationError("--this-clone only applies to a project in `committed` mode")
    if to not in ("local", project.storage):
        raise MigrationError(f"--this-clone moves to `local` or back to `{project.storage}`")
    if current == to:
        raise MigrationError(f"this clone is already in `{to}` mode")
    report = Report()
    locks = ticket._acquire_claim_locks(main)
    try:
        local = LocalStorage()
        local_file = main / settings.LOCAL_SETTINGS_FILE
        stranded = to == "local" and bool(mode.open_local_tickets(main))
        if stranded:
            # Only return to them: nothing shared is read or copied.
            events: list[dict] = []
            items: list[ClosedTicket] = []
            refusals: list[str] = []
            report.say("this clone returns to local to finish its in-flight local tickets")
        elif to == "local" and project.storage == "github":
            raise MigrationError("one clone of a `github` project cannot be moved to `local`")
        elif to == "local":
            events = _shared_events(main)
            refusals = _refusals(main, events, shared_state=False)
            items, colliding = _collisions(
                CommittedStorage().enumerate_closed(main), local.enumerate_closed(main)
            )
            report.say(f"this clone to local: {len(items)} closed ticket(s) to copy")
            if colliding:
                refusals.append("local tickets already use numbers " + ", ".join(t.number for t in colliding))
        else:
            events = gitio.ledger_read(main, LOCAL_LEDGER)
            refusals = _refusals(main, events, shared_state=False)
            held = [] if project.storage == "github" else CommittedStorage().enumerate_closed(main)
            items, colliding = _collisions(local.enumerate_closed(main), held)
            only_local = [*items, *colliding]
            report.say(f"this clone to {to}: {len(only_local)} ticket(s) exist only here")
            if only_local and not confirm:
                refusals.append(
                    "tickets exist only in this clone (they stay in .tickets/local; "
                    "pass --confirm to leave them there)"
                )
        if not apply:
            report.lines += [f"would refuse: {r}" for r in refusals]
            report.say("dry run: nothing changed (pass --apply)")
            return report
        if refusals:
            raise MigrationError("; ".join(refusals))
        if to == "local":
            exclude.add(main)
            exclude.verify(main)
            root = layout.local_root(main)
            for item in items:
                _write(root, item)
            _verify_files(root, items)
            _merge_local_events(main, events)
            settings.set_table_keys(local_file, "tickets", {"storage": "local"})
            mode.write_state(main, mode.State("local", project.epoch, override=True))
        else:
            settings.set_table_keys(local_file, "tickets", {"storage": None})
            mode.write_state(main, mode.State(project.storage, project.epoch))
        report.say("done: this clone only")
        report.applied = True
        return report
    finally:
        ticket._release_claim_locks(locks)


# ── recovery ──────────────────────────────────────────────────────────────

def recover(project_dir: Path, *, confirm: bool = False) -> Report:
    """Settle a run left by any clone: forward when its commit is on the remote,
    back otherwise."""
    main = guard.main_dir(project_dir)
    marker = _marker(_shared_events(main))
    if marker is None:
        raise MigrationError("no migration marker is set; there is nothing to recover")
    to, run, kind = str(marker.get("to")), str(marker.get("run")), marker.get("kind")
    source = {k: marker[k] for k in ("from", "from_epoch", "host", "repo") if marker.get(k)}
    source.setdefault("from", "committed" if to == "local" else "local")
    _require_main(main)
    if gitio.has_remote(main):
        gitio.git(main, "fetch", "-q", "origin", "main")
    commit = _on_origin(main, run)
    report = Report()
    direction = "forward" if commit and kind == "switch" else "back"
    report.say(f"{kind} to {to} by {marker.get('owner')}: would roll {direction}")
    if kind == "import":
        report.say(
            "the lost clone held local tickets it was adding; they stay there until "
            "an --import-local run in that clone finishes. Do not discard that clone "
            "before it does."
        )
    elif direction == "forward" and to == "local":
        origin = (
            "the issues" if source["from"] == "github"
            else f"{commit[:12]}~1 and the ledger archives"
        )
        report.say(f"the lost clone held the local copies; this clone rebuilds them from {origin}")
    elif to == "local":
        report.say("the lost clone held only copies; the source tickets are untouched")
    elif source["from"] == "local":
        report.say(
            "the lost clone held the local sources; "
            + ("they are already published" if commit else "its tickets are not on the remote")
        )
    else:
        report.say(
            "the lost clone held only copies; the "
            + ("destination has them" if commit else "source tickets are untouched")
        )
    if not confirm:
        report.say("dry run: nothing changed (pass --confirm)")
        return report
    if direction == "forward":
        if to == "local" and source["from"] == "github":
            _place_local(main, _source_backend(source).enumerate_closed(main), report)
        elif to == "local":
            _remove_archives(main, _rebuild_local(main, commit, run, report), run)
        elif to == "github" and source["from"] == "committed":
            _remove_archives(main, _proven_on_github(main, source, run), run)
        _append_shared(main, [{"event": guard.EPOCH_EVENT, "epoch": run}], _no_guard)
    elif _journal(main).get("run") == run:
        _undo_unpushed(main, to, run, source)
    _clear_marker(main)
    (main / JOURNAL).unlink(missing_ok=True)
    _log(main, "-", [], f"recovered-{direction}")
    report.say("recovered" + (f"; update this checkout to {commit[:12]}" if commit else ""))
    report.applied = True
    return report


def _archived_before_removal(main: Path, run: str) -> list[ClosedTicket]:
    """The archives as they were, when the lost run had already removed them."""
    ref = gitio.ledger_ref_name(main, gitio.has_remote(main))
    removal = gitio.git(
        main, "log", "-1", "--format=%H", "--fixed-strings", f"--grep={_REMOVAL} {run}", str(ref)
    ).stdout.strip()
    return ledger_archives(main, f"{removal}~1") if removal else []


def _rebuild_local(
    main: Path, commit: str, run: str, report: Report
) -> list[ClosedTicket]:
    """Recreate, and verify, this clone's copy of what a lost run moved. Returns
    every ticket now proven to be here."""
    prefix = f"{layout.TICKETS_DIR}/{layout.COMPLETED}/"
    listing = gitio.git(main, "ls-tree", "-r", "-z", "--name-only", f"{commit}~1", "--", prefix).stdout
    files: dict[str, dict[str, bytes]] = {}
    for path in filter(None, listing.split("\0")):
        slug, separator, rel = path[len(prefix):].partition("/")
        if separator:  # `.keep` and friends are not tickets
            files.setdefault(slug, {})[rel] = gitio.blob_bytes(main, f"{commit}~1:./{path}")
    items = [ClosedTicket(slug, "completed", docs) for slug, docs in files.items()]
    items += [t for t in CommittedStorage().enumerate_closed(main) if t.folder != "completed"]
    present = {(t.folder, t.slug) for t in items}
    items += [t for t in _archived_before_removal(main, run) if (t.folder, t.slug) not in present]
    _place_local(main, items, report)
    return items


def _proven_on_github(main: Path, source: dict, run: str) -> list[ClosedTicket]:
    """The ledger archives whose ticket the issues demonstrably hold."""
    held = {
        t.slug: {n: codec.newlines(d.decode("utf-8")) for n, d in t.files.items()}
        for t in _store(source, run).enumerate_closed(main)
    }
    return [
        item for item in CommittedStorage().enumerate_closed(main)
        if item.folder != "completed" and item.slug in held
        and all(
            held[item.slug].get(n) == codec.newlines(d.decode("utf-8"))
            for n, d in item.files.items()
        )
    ]


def _place_local(main: Path, items: list[ClosedTicket], report: Report) -> None:
    """Write `items` into this clone's local directory without replacing anything."""
    exclude.add(main)
    exclude.verify(main)
    root = layout.local_root(main)
    existing = [t for f in CLOSED_FOLDERS for t in directory_tickets(root / f, f)]
    wanted = {(t.folder, t.slug): t.files for t in items}
    for held in existing:
        if wanted.get((held.folder, held.slug), held.files) != held.files:
            raise MigrationError(
                f"{held.folder}/{held.slug} here differs from the migrated ticket; "
                "move it aside before recovering (nothing was removed)"
            )
    movable, colliding = _collisions(items, existing)
    _archive_colliding(main, colliding, report)
    for item in movable:
        if not _matches(root, item):
            _write(root, item)
    _verify_files(root, movable)
    _merge_local_events(main, gitio.ledger_read(main))


def _undo_unpushed(main: Path, to: str, run: str, source: dict) -> None:
    """Roll back this clone's own unfinished run."""
    if _head_is_run(main, run) and gitio.has_remote(main) and not _on_origin(main, run):
        gitio.git(main, "reset", "--keep", "HEAD~1")
    _restore_uncommitted(main, to, run, source)


# ── first-time setup ──────────────────────────────────────────────────────

SETUP_WARNING = (
    "Local tickets are lost with this clone, and their numbers are invisible to others."
)


def setup(
    project_dir: Path, to: str, *, repo: str | None = None, host: str | None = None,
    confirm: bool = False,
) -> Report:
    """Choose the mode of a project that has no tickets yet (`/init`). `confirm`
    accepts a repository that is not private."""
    _check_mode(to)
    main = guard.main_dir(project_dir)
    current, project, override = _current(main)
    report = Report()
    if to == current:
        report.say(f"already in `{to}` mode")
    else:
        completed = layout.completed_root(main)
        shared = _shared_events(main)
        if override or _open_numbers(shared) or (completed.is_dir() and any(completed.iterdir())):
            raise MigrationError("this project already has tickets; use `migrate-storage`")
        if project.storage != "committed":
            raise MigrationError("the mode is already set; use `migrate-storage` to change it")
        chosen: dict[str, str | None] = {"storage": to}
        if to == "github":
            target = _github_target(main, repo, host, confirm, report)
            chosen.update(target)
            exclude.add(main, layout.GITHUB)
            exclude.verify(main, layout.GITHUB)
            gitio.ensure_ledger(main)
            _record_repository(main, target)
        settings.set_table_keys(main / settings.SETTINGS_FILE, "tickets", chosen)
        report.say(f"wrote [tickets] storage = {to!r} to {settings.SETTINGS_FILE} (commit it)")
        report.applied = True
        if to == "github":
            mode.write_state(main, mode.State("github", project.epoch))
    if to == "local":
        mode.write_state(main, mode.State("local", project.epoch))
        exclude.verify(main)
        report.say(SETUP_WARNING)
    return report
