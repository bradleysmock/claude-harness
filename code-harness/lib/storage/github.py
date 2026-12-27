"""The `github` backend (ticket 0090).

One issue per ticket holds the documents; control state lives on the shared
ledger branch; the files under `.tickets/github/` are a gitignored cache. No
ticket file is committed or pushed, which the `local` backend's push guard
enforces here too."""
from __future__ import annotations

import json
import logging
import shutil
import uuid
from collections.abc import Callable
from datetime import date
from pathlib import Path
from typing import Any

from lib import gitio, settings, worktrees
from lib.storage import codec, exclude, guard, layout, records, trust
from lib.storage.base import (
    CLOSED_FOLDERS,
    OUTCOMES,
    PHASES,
    Capabilities,
    ClosedTicket,
    FetchResult,
    InvalidIdentifier,
    PublishResult,
    StorageError,
    StorageReadError,
    TicketRef,
    check_ident,
)
from lib.storage.committed import CommittedStorage, _read_file
from lib.storage.digest import DOCUMENTS, approval_digest
from lib.storage.gh import Gh, GhError, Issue
from lib.storage.local import LocalStorage

log = logging.getLogger(__name__)

#: Held in the issue.
ISSUE_DOCUMENTS = (
    *DOCUMENTS, "critic-findings.md", "requirements-findings.md", "rewritten-tests.md",
)
#: Held in the control record; these are also read from the cache on publish.
UPLOADED_CONTROLS = (
    "gate-findings.md", "gate-findings.json", "spec-coverage.md", *layout.REVIEW_RECORDS,
)
CONTROL_FILES = ("status.md", *UPLOADED_CONTROLS, layout.REFINE_MARKER, "approval.json")
STATE_DIR = ".harness/github"


def unknown_files(names) -> list[str]:
    return sorted(n for n in names if n not in ISSUE_DOCUMENTS and n not in CONTROL_FILES)


def _fields(record: dict) -> dict[str, str]:
    return layout.parse_fields(record["files"].get("status.md", ""))


class GitHubStorage(LocalStorage):
    name = "github"
    capabilities = Capabilities(may_publish_documents=False, untrusted_documents=True)
    ledger = gitio.SHARED_LEDGER

    def __init__(
        self, identity: tuple[str, str] | None = None, epoch: str | None = None,
        migrating: bool = False,
    ) -> None:
        """A migration passes the repository and epoch it is moving to, and
        writes under its own marker rather than the epoch check."""
        self._identity, self._epoch_override, self._migrating = identity, epoch, migrating

    # ── identity, epoch, and the strict write check ───────────────────────

    def _settings(self, project: Path) -> settings.TicketSettings:
        return settings.load_ticket_settings(guard.main_dir(project))

    def identity(self, project: Path) -> tuple[str, str]:
        """(host, owner/name), once the setting and the control record agree."""
        if self._identity is not None:
            return self._identity
        configured = self._settings(project)
        stored = records.read(project, records.REPOSITORY)
        host, repo = configured.host, configured.repo
        found = (host, repo)
        recorded = None if stored is None else (stored.get("host"), stored.get("repo"))
        if host is None or repo is None or recorded != found:
            raise StorageError(
                f"the ticket repository setting {found} does not match the control "
                f"record {recorded}; run `ticket migrate-storage` to change repositories"
            )
        return host, repo

    def client(self, project: Path) -> Gh:
        host, repo = self.identity(project)
        return Gh(host, repo, before_write=lambda: self.check_writable(project))

    def epoch(self, project: Path) -> str:
        return self._epoch_override or self._settings(project).epoch or "0"

    def check_writable(self, project: Path) -> None:
        """Strict: no write on a ledger that could not be refreshed."""
        if self._migrating:
            return
        records.fetch_strict(project)
        guard.check_records(project, self.guard_records(project))
        self.identity(project)

    def _push_guard(self) -> gitio.PushGuard | None:
        return (lambda repo, args: None) if self._migrating else None

    def _store(
        self, project: Path, name: str, change: Callable[[dict | None], dict | None]
    ) -> dict | None:
        self.check_writable(project)
        check = None if self._migrating else (lambda ledger: guard.check_records(project, ledger))
        return records.update(project, name, change, check=check, push_guard=self._push_guard())

    # ── records ───────────────────────────────────────────────────────────

    def _live(self, project: Path) -> dict[str, dict]:
        epoch = self.epoch(project)
        return {s: r for s, r in records.read_all(project).items() if r.get("epoch") == epoch}

    def _record(self, project: Path, slug: str) -> dict:
        record = records.read(project, slug)
        if record is None or record.get("epoch") != self.epoch(project):
            raise StorageReadError(f"no control record for ticket {slug}")
        return record

    def _slug(self, project: Path, ident: str) -> str:
        check_ident(ident)
        names = list(self._live(project))
        if not any(n.startswith(ident) for n in names):
            names = [
                f"{r['number']:04d}-{r['slug']}"
                for r in self.ledger_read(project)
                if r.get("event") == "claim" and isinstance(r.get("number"), int)
            ]
        matches = sorted({n for n in names if n.startswith(ident)})
        if ident in matches:
            return ident
        if len(matches) > 1:
            raise StorageError(f"ambiguous ticket id {ident!r}: {matches}")
        if not matches:
            raise FileNotFoundError(f"no ticket {ident!r}")
        return matches[0]

    def _change_record(self, project: Path, slug: str, apply: Callable[[dict], None]) -> dict:
        def change(current: dict | None) -> dict:
            if current is None:
                raise StorageReadError(f"no control record for ticket {slug}")
            apply(current)
            return current

        changed = self._store(project, slug, change)
        if changed is None:
            raise StorageReadError(f"the control record of ticket {slug} is gone")
        self._mirror(project, {slug: changed})
        return changed

    # ── the cache ─────────────────────────────────────────────────────────

    def root(self, project: Path) -> Path:
        return guard.main_dir(project) / layout.TICKETS_DIR / layout.GITHUB

    def _writable_root(self, project: Path) -> Path:
        exclude.verify(guard.main_dir(project), layout.GITHUB)
        return self.root(project)

    def _place(self, project: Path, slug: str, folder: str | None) -> Path:
        """`slug`'s cache directory, moved to `folder` (None: active)."""
        root = self._writable_root(project)
        target = root / slug if folder is None else root / folder / slug
        for other in (root / slug, *(root / f / slug for f in CLOSED_FOLDERS)):
            if other != target and other.is_dir():
                if target.exists():
                    shutil.rmtree(other)
                else:
                    target.parent.mkdir(parents=True, exist_ok=True)
                    other.rename(target)
        target.mkdir(parents=True, exist_ok=True)
        return target

    def _mirror(self, project: Path, found: dict[str, dict] | None = None) -> None:
        """Give every recorded ticket a cache directory with its current
        `status.md`. Reads only what was already fetched."""
        for slug, record in (self._live(project) if found is None else found).items():
            text = record["files"].get("status.md")
            if text is None:
                continue
            target = self._place(project, slug, record["closed"]) / "status.md"
            if _read_file(target) != text:
                target.write_text(text, encoding="utf-8")

    def list_refs(self, project: Path, escaped: list[str] | None = None) -> list[TicketRef]:
        if not self._migrating:
            self._mirror(project)
        return super().list_refs(project, escaped)

    def _directory(self, project: Path, slug: str) -> Path:
        record = records.read(project, slug)
        return self._place(project, slug, None if record is None else record["closed"])

    def _local_files(self, directory: Path) -> dict[str, str]:
        """The cache's files as text. Dotfiles are ignored; anything the mapping
        does not name is an error."""
        found: dict[str, Path] = {}
        for path in sorted(directory.rglob("*")):
            relative = path.relative_to(directory)
            if path.is_file() and not any(part.startswith(".") for part in relative.parts):
                found[relative.as_posix()] = path
        odd = unknown_files(found)
        if odd:
            raise StorageError(
                f"{directory.name} holds files `github` storage has no place for: {', '.join(odd)}"
            )
        return {
            name: codec.decode(name, path.read_bytes())
            for name, path in found.items()
            if name in ISSUE_DOCUMENTS or name in UPLOADED_CONTROLS
        }

    def _state_file(self, project: Path, name: str) -> Path:
        path = guard.main_dir(project) / STATE_DIR / name
        path.parent.mkdir(parents=True, exist_ok=True)
        return path

    def _base(self, project: Path, slug: str, record: dict) -> dict[str, str]:
        """The digest each cached file had when it last matched the remote. What
        a publish sent counts once `record` shows it arrived, so one that failed
        afterwards does not look like somebody else's change."""
        path = self._state_file(project, f"{check_ident(slug)}.json")
        text = _read_file(path)
        if text is None:
            return {}
        try:
            data = json.loads(text)
            base, sent = dict(data["base"]), dict(data.get("sent", {}))
        except (ValueError, KeyError, TypeError) as exc:
            raise StorageReadError(f"unreadable {path}: {exc}") from exc
        for name, digest in sent.items():
            if name in record["docs"]:
                arrived = record["docs"][name]["digest"]
            else:
                stored = record["files"].get(name)
                arrived = None if stored is None else codec.digest(stored)
            if arrived == digest:
                base[name] = digest
        return base

    def _save_base(
        self, project: Path, slug: str, base: dict[str, str], sent: dict[str, str] | None = None
    ) -> None:
        path = self._state_file(project, f"{check_ident(slug)}.json")
        path.write_text(json.dumps({"base": base, "sent": sent or {}}) + "\n", encoding="utf-8")

    def _clone_id(self, project: Path) -> str:
        path = self._state_file(project, "clone-id")
        found = _read_file(path)
        if found and found.strip():
            return found.strip()
        email = gitio.git(project, "config", "user.email", check=False).stdout.strip()
        value = f"{email}:{uuid.uuid4().hex[:8]}"
        path.write_text(f"{value}\n", encoding="utf-8")
        return value

    # ── ledger: the shared one ────────────────────────────────────────────

    def ledger_fetch(self, project: Path) -> bool:
        return CommittedStorage.ledger_fetch(self, project)

    def guard_records(self, project: Path) -> list[dict]:
        return CommittedStorage.ledger_read(self, project)

    def ledger_append(
        self,
        project: Path,
        build: Callable[[list[dict]], tuple[list[dict], Any]],
        *,
        push: bool = True,
        max_retries: int = 5,
    ) -> Any:
        self.check_writable(project)
        return CommittedStorage.ledger_append(
            self, project, build, push=push, max_retries=max_retries
        )

    def ledger_close(
        self, project: Path, event: dict, docs: dict[str, str], *, push: bool = True
    ) -> None:
        """The event only: documents stay in the issue."""
        self.check_writable(project)
        CommittedStorage.ledger_close(self, project, event, {}, push=push)

    def ensure_ledger(self, project: Path, *, push: bool = True) -> None:
        CommittedStorage.ensure_ledger(self, project, push=push)

    # ── the issue ─────────────────────────────────────────────────────────

    def _ensure_issue(self, project: Path, slug: str, client: Gh) -> dict:
        """The record with its bound issue: found by marker after a lost create,
        else created."""
        record = self._record(project, slug)
        if record["issue"] is not None:
            return record
        number = self._find_issue(slug, record, client)
        if number is None:
            marker = codec.Marker(client.repo, slug, "-", 1, 1, record["epoch"], "-", record["key"])
            title = _fields(record).get("title", slug)
            number = client.create_issue(f"{slug[:4]}: {title}", codec.body(marker, trust.PLACEHOLDER))

        def bind(current: dict) -> None:
            if current["issue"] not in (None, number):
                raise StorageError(f"{slug} was bound to another issue meanwhile")
            current["issue"] = number

        return self._change_record(project, slug, bind)

    def _find_issue(self, slug: str, record: dict, client: Gh) -> int | None:
        """The issue a lost create left for ``record``: one a writer opened that
        carries its marker; None when there is none."""
        epoch = record["epoch"]
        matches = []
        for head in client.issues():
            parsed = codec.parse(head.body)
            if parsed is None:
                continue
            marker = parsed[0]
            found = (marker.repo, marker.ticket, marker.epoch, marker.key)
            if found == (client.repo, slug, epoch, record["key"]):
                if client.is_writer(head.author):
                    matches.append(head.number)
        if len(matches) > 1:
            raise StorageError(
                f"multiple issues carry the marker of {slug}: {sorted(matches)}; "
                "keep only one"
            )
        return matches[0] if matches else None

    def _remote(self, project: Path, slug: str) -> tuple[dict, dict[str, str], list[str]]:
        """(record, document texts, problems) from a strict fetch."""
        records.fetch_strict(project)
        client = self.client(project)
        record = self._record(project, slug)
        if record["issue"] is None:
            return record, {}, ["no issue is bound yet (`ticket publish` creates it)"]
        issue = client.issue(record["issue"])
        texts, problems = trust.assemble(client, record, issue, slug)
        if record["pending"]:
            note = "an unfinished publish is pending, owned by " + record["pending"]["owner"]
            problems = [note, *problems]
        return record, texts, problems

    def _sweep(self, project: Path, slug: str, client: Gh) -> None:
        """Remove comments the manifest no longer uses; leftovers are retried."""
        gone = []
        for identifier in self._record(project, slug)["obsolete"]:
            try:
                client.remove_comment(identifier)
                gone.append(identifier)
            except GhError as exc:
                log.warning("old comment %s of %s is still there: %s", identifier, slug, exc)
        if gone:
            self._change_record(
                project, slug,
                lambda r: r.__setitem__("obsolete", [i for i in r["obsolete"] if i not in gone]),
            )

    def _stopped_by(
        self, client: Gh, record: dict, issue: Issue, slug: str, names: list[str]
    ) -> str:
        """Why the remote is not what a publish of `names` started from."""
        items = {i.id: i for i in (issue.body, *issue.comments)}
        pending = (record["pending"] or {}).get("docs", {})
        if trust.PROBLEM in names and trust.body_edit(record, issue) is not None:
            return trust.BODY_EDITED
        for name in names:
            entry = record["docs"].get(name)
            if entry is None:
                continue
            for position, identifier in enumerate(entry["chunks"]):
                # A resumed publish may already have rewritten the body.
                also = pending[name]["parts"][0] if identifier == 0 and name in pending else None
                problem = trust.chunk_problem(
                    items, client.repo, slug, name, entry, position, also
                )
                if problem:
                    return problem
        for marker, item in trust.unlisted(client, record, issue, slug):
            if marker.digest != pending.get(marker.doc, {}).get("digest"):
                return f"unlisted chunk of {marker.doc} in comment {item.id}"
        return ""

    def push_documents(self, project: Path, slug: str, todo: dict[str, str]) -> str:
        """Write `todo` to the issue: pending manifest, issue writes, read back,
        promote. "" on success, else why the remote stopped it."""
        client = self.client(project)
        record = self._ensure_issue(project, slug, client)
        me = self._clone_id(project)
        previous = record["pending"]
        if previous and previous["owner"] != me:
            raise StorageError(
                f"{slug} has an unfinished publish by {previous['owner']}: re-run it there, "
                "or discard it with `ticket adopt`"
            )
        number = record["issue"]
        issue = client.issue(number)
        stopped = self._stopped_by(client, record, issue, slug, sorted(todo))
        if stopped:
            return stopped

        parts = {name: codec.split(text) for name, text in todo.items()}
        entries: dict[str, dict[str, Any]] = {
            name: {
                "digest": codec.digest(todo[name]),
                "parts": [codec.digest(p) for p in chunks],
                "chunks": [None] * len(chunks),
            }
            for name, chunks in parts.items()
        }
        if trust.PROBLEM in entries:
            entries[trust.PROBLEM]["chunks"][0] = 0
        # Comments an earlier attempt of ours made, recorded or not.
        old_pending = (previous or {}).get("docs", {})
        orphans = {
            item.id
            for marker, item in trust.unlisted(client, record, issue, slug)
            if marker.digest == old_pending.get(marker.doc, {}).get("digest")
        } | {i for e in old_pending.values() for i in e["chunks"] if i}
        existing = {}
        for item in issue.comments:
            parsed = codec.parse(item.body)
            if parsed and item.id in orphans and client.is_writer(item.author):
                marker = parsed[0]
                existing[(marker.doc, marker.index, marker.total, marker.digest)] = item.id
        for name, entry in entries.items():
            for position, identifier in enumerate(entry["chunks"]):
                key = (name, position + 1, len(parts[name]), entry["digest"])
                if identifier is None and key in existing:
                    entry["chunks"][position] = existing[key]
        reused = {i for e in entries.values() for i in e["chunks"] if i}
        seen = {name: record["docs"].get(name) for name in todo}

        def start(current: dict) -> None:
            if current["pending"] and current["pending"]["owner"] != me:
                raise StorageError(f"another publish of {slug} started meanwhile")
            if {n: current["docs"].get(n) for n in todo} != seen:
                raise StorageError(f"{slug} changed while publishing")
            current["pending"] = {"owner": me, "docs": entries}
            current["obsolete"] = sorted(set(current["obsolete"]) | (orphans - reused))

        self._change_record(project, slug, start)

        def marker_for(name: str, position: int) -> codec.Marker:
            return codec.Marker(
                client.repo, slug, name, position + 1, len(parts[name]),
                record["epoch"], entries[name]["digest"], record["key"],
            )

        for name, entry in entries.items():
            for position, identifier in enumerate(entry["chunks"]):
                if identifier is None:
                    body = codec.body(marker_for(name, position), parts[name][position])
                    entry["chunks"][position] = client.comment(number, body)

        def remember(current: dict) -> None:
            if (current["pending"] or {}).get("owner") != me:
                raise StorageError(f"the pending publish of {slug} was taken over")
            current["pending"] = {"owner": me, "docs": entries}

        self._change_record(project, slug, remember)
        if trust.PROBLEM in entries:
            body = codec.body(marker_for(trust.PROBLEM, 0), parts[trust.PROBLEM][0])
            client.update_issue(number, body=body)

        # The write responses prove nothing: read every chunk back.
        written = client.issue(number)
        items = {i.id: i for i in (written.body, *written.comments)}
        for name, entry in entries.items():
            for position in range(len(entry["chunks"])):
                problem = trust.chunk_problem(items, client.repo, slug, name, entry, position)
                if problem:
                    raise StorageError(f"publishing {slug} did not take effect: {problem}")

        def promote(current: dict) -> None:
            if current["pending"] != {"owner": me, "docs": entries}:
                raise StorageError(f"the pending publish of {slug} was taken over")
            replaced = {
                i for n in entries for i in current["docs"].get(n, {}).get("chunks", []) if i
            }
            kept = {i for e in entries.values() for i in e["chunks"] if i}
            current["docs"].update(entries)
            current["obsolete"] = sorted((set(current["obsolete"]) | replaced) - kept)
            current["pending"] = None

        self._change_record(project, slug, promote)
        self._sweep(project, slug, client)
        return ""

    # ── persistence ───────────────────────────────────────────────────────

    def save_record(self, project: Path, directory: Path, slug: str, name: str) -> None:
        """Upload the cached record into the control record."""
        self.check_writable(project)
        text = codec.decode(name, (directory / name).read_bytes())
        base = self._base(project, slug, self._record(project, slug))
        seen = (base.get(name), codec.digest(text))

        def keep(current: dict) -> None:
            stored = current["files"].get(name)
            if stored is not None and codec.digest(stored) not in seen:
                raise StorageError(
                    f"{name} of {slug} changed remotely; run `ticket sync {slug}` first"
                )
            current["files"][name] = text

        self._change_record(project, slug, keep)
        base[name] = codec.digest(text)
        self._save_base(project, slug, base)

    def unsaved_record(self, project: Path, branch: str, slug: str, name: str) -> bool:
        cached = _read_file(self._directory(project, slug) / name)
        stored = self._record(project, slug)["files"].get(name)
        if cached is None or stored is None:
            return cached is not stored
        return codec.digest(cached) != codec.digest(stored)

    def publish(self, project: Path, ident: str, event: str, *, push: bool = False) -> PublishResult:
        """Send this clone's unpublished edits to the issue and control record.
        `event` and `push` are for backends that commit; nothing is committed."""
        self.check_writable(project)
        slug = self._slug(project, ident)
        self._ensure_record(project, slug)
        client = self.client(project)
        record = self._ensure_issue(project, slug, client)
        directory = self._directory(project, slug)
        local = self._local_files(directory)
        base = self._base(project, slug, record)
        todo: dict[str, str] = {}
        controls: dict[str, str] = {}
        for name, text in local.items():
            if name in ISSUE_DOCUMENTS:
                remote = record["docs"].get(name, {}).get("digest")
                pick = todo
            else:
                stored = record["files"].get(name)
                remote = None if stored is None else codec.digest(stored)
                pick = controls
            mine = codec.digest(text)
            if mine == remote:
                base[name] = mine
            elif mine == base.get(name):
                continue  # not edited here; the cache is merely behind
            elif remote is not None and remote != base.get(name):
                return PublishResult("remote-changed", f"{name} also changed remotely")
            else:
                pick[name] = text
        pending = record["pending"]
        if pending and pending["owner"] == self._clone_id(project):
            todo.update({n: local[n] for n in pending["docs"] if n in local})
        sending = {n: codec.digest(t) for n, t in {**todo, **controls}.items()}
        self._save_base(project, slug, base, sent=sending)
        if todo:
            stopped = self.push_documents(project, slug, todo)
            if stopped:
                return PublishResult("remote-changed", stopped)
            base.update({n: codec.digest(t) for n, t in todo.items()})
        elif record["obsolete"]:
            self._sweep(project, slug, client)
        if controls:
            seen = {n: record["files"].get(n) for n in controls}

            def keep(current: dict) -> None:
                if {n: current["files"].get(n) for n in controls} != seen:
                    raise StorageError(f"{slug} changed while publishing")
                current["files"].update(controls)

            self._change_record(project, slug, keep)
            base.update({n: codec.digest(t) for n, t in controls.items()})
        self._save_base(project, slug, base)
        return PublishResult("pushed" if todo or controls else "nothing")

    def fetch(self, project: Path, ident: str) -> FetchResult:
        """Bring the cache up to the remote, or change nothing."""
        records.fetch_strict(project)
        slug = self._slug(project, ident)
        self._mirror(project)
        record, texts, problems = self._remote(project, slug)
        if problems:
            return FetchResult("remote-changed", detail="; ".join(problems))
        remote = dict(texts)
        remote.update({n: t for n, t in record["files"].items() if n in UPLOADED_CONTROLS})
        directory = self._directory(project, slug)
        local = self._local_files(directory)
        base = self._base(project, slug, record)
        incoming: dict[str, str] = {}
        conflicts = []
        for name, text in remote.items():
            theirs = codec.digest(text)
            mine = None if name not in local else codec.digest(local[name])
            if mine == theirs:
                base[name] = theirs
            elif mine is None or mine == base.get(name):
                incoming[name] = text
            elif theirs != base.get(name):
                conflicts.append(name)
        if conflicts:
            return FetchResult(
                "dirty", detail=f"unpublished edits would be overwritten: {', '.join(conflicts)}"
            )
        for name, text in incoming.items():
            (directory / name).write_text(text, encoding="utf-8", newline="")
            base[name] = codec.digest(text)
        marker = record["files"].get(layout.REFINE_MARKER)
        if marker is None:
            (directory / layout.REFINE_MARKER).unlink(missing_ok=True)
        else:
            (directory / layout.REFINE_MARKER).write_text(marker, encoding="utf-8")
        self._save_base(project, slug, base)
        changed = tuple(sorted(incoming))
        return FetchResult("updated" if changed else "unchanged", changed)

    def sync(self, project: Path, ident: str) -> tuple[str, ...]:
        """Finish this clone's own interrupted publish, then fetch. Returns what
        changed, for the lead to see before it is used."""
        records.fetch_strict(project)
        slug = self._slug(project, ident)
        record = records.read(project, slug)
        if record is not None and record.get("epoch") == self.epoch(project):
            pending = record["pending"]
            if record["issue"] is None or (pending and pending["owner"] == self._clone_id(project)):
                self.publish(project, slug, "")
        result = self.fetch(project, slug)
        if result.status in ("dirty", "remote-changed"):
            raise StorageError(f"cannot sync {slug} ({result.status}): {result.detail}")
        return result.changed

    def adopt_preview(self, project: Path, ident: str) -> trust.Preview:
        records.fetch_strict(project)
        slug = self._slug(project, ident)
        record = self._record(project, slug)
        if record["issue"] is None:
            raise StorageError("nothing to adopt: no issue is bound")
        client = self.client(project)
        return trust.preview(client, record, client.issue(record["issue"]), slug, ISSUE_DOCUMENTS)

    def adopt_confirm(self, project: Path, ident: str, token: str) -> tuple[str, ...]:
        """Record exactly the content the preview named by `token` showed."""
        self.check_writable(project)
        shown = self.adopt_preview(project, ident)
        if shown.token != token:
            raise StorageError("the issue changed since it was shown; review it again")
        slug = self._slug(project, ident)
        self._rewrite_body(project, slug, shown)

        def accept(current: dict) -> None:
            if (current["docs"], current["pending"]) != (shown.docs, shown.pending):
                raise StorageError("the ticket changed since it was shown; review it again")
            pending = (current["pending"] or {}).get("docs", {})
            dropped = {i for e in pending.values() for i in e["chunks"] if i} | shown.strays
            dropped |= {
                i for n in shown.entries for i in current["docs"].get(n, {}).get("chunks", []) if i
            }
            current["docs"].update(shown.entries)
            kept = {i for e in current["docs"].values() for i in e["chunks"] if i}
            current["obsolete"] = sorted((set(current["obsolete"]) | dropped) - kept)
            current["pending"] = None

        self._change_record(project, slug, accept)
        self._sweep(project, slug, self.client(project))
        return tuple(sorted(shown.entries))

    def _rewrite_body(self, project: Path, slug: str, shown: trust.Preview) -> None:
        """Mark adopted body text as problem.md, or put the placeholder back over
        a discarded first publish."""
        lost = (shown.pending or {}).get("docs", {})
        discarded = trust.PROBLEM in lost and trust.PROBLEM not in {*shown.docs, *shown.entries}
        if shown.typed is None and not discarded:
            return
        record = self._record(project, slug)
        if (record["docs"], record["pending"]) != (shown.docs, shown.pending):
            raise StorageError("the ticket changed since it was shown; review it again")
        client = self.client(project)
        text = trust.PLACEHOLDER if shown.typed is None else shown.typed
        doc, digest = ("-", "-") if shown.typed is None else (trust.PROBLEM, codec.digest(text))
        marker = codec.Marker(client.repo, slug, doc, 1, 1, record["epoch"], digest, record["key"])
        client.update_issue(record["issue"], body=codec.body(marker, text))
        if codec.content(client.issue(record["issue"]).body.body) != codec.newlines(text):
            raise StorageError(f"rewriting the issue body of {slug} did not take effect")

    # ── preflights and approval ───────────────────────────────────────────

    def _approval_problems(self, record: dict, texts: dict[str, str]) -> list[str]:
        approval = record["approval"]
        if approval is None:
            return ["the design has no recorded approval (`ticket approve`)"]
        try:
            current = approval_digest({n: texts.get(n) for n in DOCUMENTS})
        except ValueError as exc:
            return [f"the approval cannot be verified: {exc}"]
        return [] if current == approval["digest"] else ["the design changed since it was approved"]

    def _cache_problems(
        self, project: Path, slug: str, record: dict, texts: dict[str, str]
    ) -> list[str]:
        local = self._local_files(self._directory(project, slug))
        base = self._base(project, slug, record)
        problems = []
        for name in ISSUE_DOCUMENTS:
            mine = None if name not in local else codec.digest(local[name])
            theirs = None if name not in texts else codec.digest(texts[name])
            if mine == theirs:
                continue
            if theirs is not None and mine in (None, base.get(name)):
                problems.append(f"{name} here is behind the issue: run `ticket sync {slug[:4]}`")
            else:
                problems.append(f"{name} has unpublished edits: run `ticket publish {slug[:4]}`")
        return problems

    def verify_approval(self, project: Path, ident: str) -> list[str]:
        try:
            records.fetch_strict(project)
            record, texts, problems = self._remote(project, self._slug(project, ident))
        except (StorageError, OSError) as exc:
            return [str(exc)]
        return problems or self._approval_problems(record, texts)

    def preflight(self, project: Path, ident: str, phase: str) -> list[str]:
        if phase not in PHASES:
            raise InvalidIdentifier(f"unknown preflight phase {phase!r}")
        try:
            records.fetch_strict(project)
            slug = self._slug(project, ident)
            self._mirror(project)
            record, texts, problems = self._remote(project, slug)
            if problems:
                return problems
            problems = self._cache_problems(project, slug, record, texts)
        except (StorageError, OSError) as exc:
            return [str(exc)]
        return problems + self._approval_problems(record, texts)

    def approve(self, project: Path, ident: str) -> PublishResult:
        self.check_writable(project)
        slug = self._slug(project, ident)
        record, texts, problems = self._remote(project, slug)
        problems = problems or self._cache_problems(project, slug, record, texts)
        if problems:
            raise StorageError("cannot approve: " + "; ".join(problems))
        digest = approval_digest({n: texts.get(n) for n in DOCUMENTS})
        seen = record["docs"]

        def stamp(current: dict) -> None:
            if current["docs"] != seen or current["pending"]:
                raise StorageError(f"{slug} changed while it was being approved")
            current["approval"] = {"digest": digest, "at": date.today().isoformat()}

        self._change_record(project, slug, stamp)
        return PublishResult("pushed")

    def approval_key(self, directory: Path, fields: dict[str, str]) -> str:
        return ""

    def drift_since(self, checkout: Path, directory: Path, commit: str) -> str:
        return "the autopilot watcher does not support `github` ticket storage"

    def approval_drift(self, project: Path, ident: str) -> str:
        problems = self.verify_approval(project, ident)
        return problems[0] if problems else ""

    # ── control state ─────────────────────────────────────────────────────

    def control_get(self, project: Path, ident: str, key: str) -> str | None:
        gating = key == "marker.refine-touched"  # it halts delivery: never guess
        if gating:
            records.fetch_strict(project)
        elif key != "approval":
            key = self._field_name(key)
        try:
            slug = self._slug(project, ident)
        except FileNotFoundError:
            if gating:
                raise
            return None
        if gating:
            return self._record(project, slug)["files"].get(layout.REFINE_MARKER)
        record = records.read(project, slug)
        if record is None:
            return None
        if key == "approval":
            approval = record["approval"]
            return None if approval is None else f"{approval['at']} {approval['digest']}"
        return _fields(record).get(key)

    def control_set(self, project: Path, ident: str, key: str, value: str) -> None:
        if key == "approval":
            raise InvalidIdentifier("approval is written only by `approve`")
        name = None if key == "marker.refine-touched" else self._checked_field(key, value)
        self.check_writable(project)
        slug = self._slug(project, ident)
        if key == "depends-on":
            self._check_dependencies(project, self._directory(project, slug), value)

        def apply(record: dict) -> None:
            if name is None:
                text = value if value.endswith("\n") else f"{value}\n"
                record["files"][layout.REFINE_MARKER] = text
                return
            text = record["files"].get("status.md", "")
            record["files"]["status.md"] = (
                layout.stamp_status(text, value) if key == "status"
                else layout.rewrite_field(text, name, value)
            )

        self._change_record(project, slug, apply)

    def control_delete(self, project: Path, ident: str, key: str) -> None:
        name = None if key in ("approval", "marker.refine-touched") else self._field_name(key)
        if name == "status":
            raise InvalidIdentifier("status cannot be removed")
        self.check_writable(project)
        slug = self._slug(project, ident)

        def apply(record: dict) -> None:
            if key == "approval":
                record["approval"] = None
            elif key == "marker.refine-touched":
                record["files"].pop(layout.REFINE_MARKER, None)
            else:
                text = record["files"].get("status.md", "")
                record["files"]["status.md"] = layout.remove_field(text, str(name))

        self._change_record(project, slug, apply)
        if key == "marker.refine-touched":
            (self._directory(project, slug) / layout.REFINE_MARKER).unlink(missing_ok=True)

    # ── reads ─────────────────────────────────────────────────────────────

    def read_at(self, project: Path, rev: str, slug: str, name: str) -> str | None:
        """Current state; control files come from the record."""
        check_ident(slug)
        if name in (layout.REFINE_MARKER, "status.md"):
            record = records.read(project, slug)
            if record is None:
                raise StorageReadError(f"no control record for ticket {slug}")
            return record["files"].get(name)
        return self.read(project, slug, name)

    def enumerate_closed(self, project: Path) -> list[ClosedTicket]:
        records.fetch_strict(project)
        client = self.client(project)
        found = []
        for slug, record in sorted(self._live(project).items()):
            folder = record["closed"]
            if folder is None:
                continue
            texts: dict[str, str] = {}
            if record["issue"] is not None:
                texts, problems = trust.assemble(
                    client, record, client.issue(record["issue"]), slug
                )
                if record["pending"] or problems:
                    raise StorageError(f"{slug} cannot be read: {problems or 'publish pending'}")
            files = {**record["files"], **texts}
            found.append(ClosedTicket(slug, folder, {n: t.encode("utf-8") for n, t in files.items()}))
        return found

    # ── lifecycle ─────────────────────────────────────────────────────────

    def _ensure_record(self, project: Path, slug: str, stub: str | None = None) -> None:
        """A record for `slug`, rebuilt from the cached stub if a claim was cut short."""
        record = records.read(project, slug)
        epoch = self.epoch(project)
        if record is not None and record.get("epoch") == epoch:
            return
        if stub is None:
            stub = _read_file(self.root(project) / slug / "status.md")
        if stub is None:
            raise StorageReadError(f"no control record for ticket {slug}")

        def create(current: dict | None) -> dict:
            if current is not None and current.get("epoch") == epoch:
                return current
            made = records.empty(epoch)
            made["files"]["status.md"] = stub
            return made

        self._store(project, slug, create)

    def materialize_claim(self, project: Path, slug: str, stub: str, *, push: bool) -> None:
        """The code branch and worktree, the control record, and the issue."""
        check_ident(slug)
        directory = self._writable_root(project) / slug
        worktrees.create(project, f"ticket/{slug}", "HEAD")
        directory.mkdir(parents=True, exist_ok=True)
        if not (directory / "status.md").exists():
            (directory / "status.md").write_text(stub, encoding="utf-8")
        self._ensure_record(project, slug, stub)
        self._mirror(project)
        self._ensure_issue(project, slug, self.client(project))

    def discard_claim(self, project: Path, slug: str) -> None:
        """Undo a failed claim's state (ticket 0103): mark its control record
        abandoned and file the cache under `abandoned/`; close its issue
        `not_planned`: the bound one, or one a lost create left (never create
        one to close it)."""
        check_ident(slug)
        record = records.read(project, slug)
        if record is None or record.get("epoch") != self.epoch(project):
            LocalStorage.discard_claim(self, project, slug)
            return

        def abandon(current: dict) -> None:
            text = current["files"].get("status.md", "")
            current["files"]["status.md"] = layout.stamp_status(text, "abandoned")
            current["closed"] = "abandoned"

        changed = self._change_record(project, slug, abandon)
        client = self.client(project)
        number = changed.get("issue")
        if number is None:
            number = self._find_issue(slug, changed, client)
        if number is not None:
            client.update_issue(number, state="closed", state_reason="not_planned")

    def close_stage(self, project: Path, slug: str, outcome: str) -> None:
        """Nothing goes into the delivery commit. A cancelled ticket's last
        edits are published before its branch is removed."""
        check_ident(slug)
        if outcome not in OUTCOMES:
            raise InvalidIdentifier(f"unknown close outcome {outcome!r}")
        if outcome != "delivered":
            self._publish_last(project, slug)

    def _publish_last(self, project: Path, slug: str) -> None:
        result = self.publish(project, slug, "")
        if result.status == "remote-changed":
            raise StorageError(f"cannot close {slug}: {result.detail}")

    def close_finalize(self, project: Path, slug: str, outcome: str) -> None:
        """After the close is durable: record it, close the issue, file the
        cache. Safe to run again."""
        check_ident(slug)
        if outcome not in OUTCOMES:
            raise InvalidIdentifier(f"unknown close outcome {outcome!r}")
        self.check_writable(project)
        status = "done" if outcome == "delivered" else outcome
        folder = layout.COMPLETED if outcome == "delivered" else outcome
        self._ensure_record(project, slug)
        if self._record(project, slug)["closed"] != folder:
            self._publish_last(project, slug)
        client = self.client(project)
        record = self._ensure_issue(project, slug, client)
        reason = "completed" if outcome == "delivered" else "not_planned"
        client.update_issue(record["issue"], state="closed", state_reason=reason)

        def close(current: dict) -> None:
            text = current["files"].get("status.md", "")
            current["files"]["status.md"] = layout.stamp_status(text, status)
            current["closed"] = folder
            current["files"].pop(layout.REFINE_MARKER, None)

        self._change_record(project, slug, close)
        (self._directory(project, slug) / layout.REFINE_MARKER).unlink(missing_ok=True)

    def reopen(
        self, project: Path, slug: str, stub: str, *, delivered: bool, push: bool
    ) -> None:
        check_ident(slug)
        self.check_writable(project)
        self._ensure_record(project, slug, stub)
        client = self.client(project)
        record = self._ensure_issue(project, slug, client)
        main = worktrees.main_project_dir(project)
        exists = gitio.git(project, "rev-parse", "--verify", "--quiet", "refs/heads/main", check=False)
        base = "main" if exists.returncode == 0 else gitio.git(main, "rev-parse", "HEAD").stdout.strip()
        worktrees.create(project, f"ticket/{slug}", base)

        def open_again(current: dict) -> None:
            text = current["files"].get("status.md", "") or stub
            current["files"]["status.md"] = layout.stamp_status(text, "solution")
            current["approval"] = None
            current["closed"] = None
            for name in layout.REVIEW_RECORDS:
                current["files"].pop(name, None)

        self._change_record(project, slug, open_again)
        for name in layout.REVIEW_RECORDS:
            (self._directory(project, slug) / name).unlink(missing_ok=True)
        client.update_issue(record["issue"], state="open", state_reason="reopened")
        self.sync(project, slug)

    def archived_documents(self, project: Path, slug: str) -> tuple[dict[str, str], bool]:
        self._mirror(project)
        return super().archived_documents(project, slug)
