"""The `local` backend (ticket 0089): tickets live untracked under
`.tickets/local/` in the main checkout's project dir. Nothing about a ticket's
documents is committed or pushed; code branches and delivery work as before."""
from __future__ import annotations

import json
import shutil
from collections.abc import Callable
from datetime import date
from pathlib import Path
from typing import Any

from lib import gitio, worktrees
from lib.storage import exclude, guard, layout, push_guard
from lib.storage.base import (
    CLOSED_FOLDERS,
    OUTCOMES,
    PHASES,
    Capabilities,
    ClosedTicket,
    FetchResult,
    InvalidIdentifier,
    PublishResult,
    StorageReadError,
    TicketRef,
    check_document,
    check_ident,
    contained,
)
from lib.storage.committed import (
    CommittedStorage,
    _children,
    _read_file,
    directory_tickets,
)
from lib.storage.digest import DOCUMENTS, approval_digest

LOCAL_LEDGER = gitio.LedgerRef(
    branch="tickets-local", remote="never", full="refs/harness/tickets-local"
)
APPROVAL_FILE = "approval.json"
CLOSED = ("cancelled", "abandoned")


class LocalStorage(CommittedStorage):
    name = "local"
    capabilities = Capabilities(may_publish_documents=False, untrusted_documents=False)
    ledger = LOCAL_LEDGER

    # ── where things are ──────────────────────────────────────────────────

    def root(self, project: Path) -> Path:
        return layout.local_root(guard.main_dir(project))

    def _writable_root(self, project: Path) -> Path:
        """The root, once git is confirmed to ignore it."""
        main = guard.main_dir(project)
        exclude.verify(main)
        return layout.local_root(main)

    def has_tickets(self, project: Path) -> bool:
        return self.root(project).is_dir() or super().has_tickets(project)

    def list_refs(self, project: Path, escaped: list[str] | None = None) -> list[TicketRef]:
        root = self.root(project)
        refs: list[TicketRef] = []
        for base, completed in ((root, False), (root / layout.COMPLETED, True)):
            for child in _children(base):
                if child.name[:1] in (".", "_") or not child.name[:4].isdigit():
                    continue
                if not child.is_dir():
                    continue
                try:
                    contained(child, root)
                except InvalidIdentifier:
                    if escaped is None:
                        raise
                    escaped.append(child.name)
                    continue
                refs.append(TicketRef(child.name, child, completed))
        return refs

    def ticket_dir(self, project: Path, ident: str) -> Path | None:
        ref = self.find(project, ident)
        return None if ref is None else ref.path

    def status_dir(self, project: Path, checkout: Path, slug: str) -> Path:
        return self.root(project) / check_ident(slug)

    @staticmethod
    def _checkout_of(directory: Path) -> Path:
        return directory

    # ── ledger: local, never pushed ───────────────────────────────────────

    def _shared(self, project: Path) -> list[dict]:
        try:
            return gitio.ledger_read(project, gitio.SHARED_LEDGER)
        except gitio.LedgerReadError as exc:
            raise StorageReadError(str(exc)) from exc

    def guard_records(self, project: Path) -> list[dict]:
        return self._shared(project)

    def ledger_fetch(self, project: Path) -> bool:
        if not gitio.has_remote(project):
            return True
        return gitio.fetch_ledger(project, timeout=guard.FETCH_TIMEOUT_SECONDS)

    def ledger_append(
        self,
        project: Path,
        build: Callable[[list[dict]], tuple[list[dict], Any]],
        *,
        push: bool = True,
        max_retries: int = 5,
    ) -> Any:
        guard.check_writable(project, self)
        self._writable_root(project)

        def numbered(records: list[dict]) -> tuple[list[dict], Any]:
            shared = self._shared(project)
            guard.check_records(project, shared)
            # A new number follows both ledgers.
            return build([r for r in shared if r.get("event") == "claim"] + records)

        return gitio.ledger_append(
            project, numbered, push=False, max_retries=max_retries, ledger=self.ledger
        )

    def ledger_close(
        self, project: Path, event: dict, docs: dict[str, str], *, push: bool = True
    ) -> None:
        """Record a cancel/abandon locally; `close_finalize` archives the files."""
        key = (event["event"], event["number"])

        def build(records: list[dict]) -> tuple[list[dict], None]:
            seen = any((r.get("event"), r.get("number")) == key for r in records)
            return ([] if seen else [event]), None

        self.ledger_append(project, build, push=False)

    def ensure_ledger(self, project: Path, *, push: bool = True) -> None:
        gitio.ensure_ledger(project, push=False, ledger=self.ledger)

    # ── reads ─────────────────────────────────────────────────────────────

    def read(self, project: Path, ident: str, name: str) -> str | None:
        check_document(name)
        ref = self.find(project, ident)
        return None if ref is None else _read_file(contained(ref.path / name, ref.path))

    def read_at(self, project: Path, rev: str, slug: str, name: str) -> str | None:
        """No git documents: the current state."""
        return self.read(project, check_ident(slug), name)

    def slug_at(self, project: Path, rev: str, number: str) -> str | None:
        ref = self.find(project, number)
        return None if ref is None else ref.slug

    def documents(self, project: Path, slug: str, branch: str) -> dict[str, str]:
        directory = self.ticket_dir(project, check_ident(slug))
        return {} if directory is None else self._tree(directory)

    def _archive_dir(self, project: Path, slug: str) -> tuple[Path, bool] | None:
        root = self.root(project)
        if (root / layout.COMPLETED / slug).is_dir():
            return root / layout.COMPLETED / slug, True
        for event in CLOSED:
            if (root / event / slug).is_dir():
                return root / event / slug, False
        return None

    def archived_documents(self, project: Path, slug: str) -> tuple[dict[str, str], bool]:
        found = self._archive_dir(project, check_ident(slug))
        if found is None:
            return {}, False
        return self._tree(found[0]), found[1]

    # ── working copy and control state ────────────────────────────────────

    def materialize_claim(self, project: Path, slug: str, stub: str, *, push: bool) -> None:
        """The code branch and worktree, and the stub in the local ticket dir."""
        directory = self._writable_root(project) / check_ident(slug)
        worktrees.create(project, f"ticket/{slug}", "HEAD")
        if (directory / "status.md").exists():
            return
        directory.mkdir(parents=True, exist_ok=True)
        (directory / "status.md").write_text(stub, encoding="utf-8")

    def discard_claim(self, project: Path, slug: str) -> None:
        """Undo a failed claim's state (ticket 0103): file the cached stub under
        `abandoned/`, marked abandoned, so nothing reads it as in progress."""
        root = self._writable_root(project)
        source = root / check_ident(slug)
        if not source.is_dir():
            return
        target = root / "abandoned" / slug
        if target.exists():
            shutil.rmtree(source)
        else:
            target.parent.mkdir(parents=True, exist_ok=True)
            source.rename(target)
        status = target / "status.md"
        text = _read_file(status)
        if text is not None:
            status.write_text(layout.stamp_status(text, "abandoned"), encoding="utf-8")

    def _require_dir(self, project: Path, ident: str) -> Path:
        self._writable_root(project)
        return super()._require_dir(project, ident)

    def _marker(self, project: Path, ident: str) -> str | None:
        directory = self.ticket_dir(project, check_ident(ident))
        if directory is None:
            raise StorageReadError(f"cannot locate ticket {ident!r} to read its refine marker")
        return _read_file(contained(directory / layout.REFINE_MARKER, directory))

    def set_status(self, project: Path, ident: str, status: str, *, push: bool = False) -> str:
        self.control_set(project, ident, "status", status)
        return f"chore(ticket): {ident[:4]} → {status}"

    def control_get(self, project: Path, ident: str, key: str) -> str | None:
        if key != "approval":
            return super().control_get(project, ident, key)
        directory = self.ticket_dir(project, ident)
        if directory is None:
            return None
        record = self._approval(directory)
        return None if record is None else f"{record['at']} {record['digest']}"

    def control_delete(self, project: Path, ident: str, key: str) -> None:
        if key != "approval":
            return super().control_delete(project, ident, key)
        guard.check_writable(project, self)
        (self._require_dir(project, ident) / APPROVAL_FILE).unlink(missing_ok=True)

    # ── approval: a digest of the design ──────────────────────────────────

    @staticmethod
    def _approval(directory: Path) -> dict[str, str] | None:
        text = _read_file(directory / APPROVAL_FILE)
        if text is None:
            return None
        try:
            record = json.loads(text)
            return {"digest": str(record["digest"]), "at": str(record["at"])}
        except (ValueError, KeyError, TypeError) as exc:
            raise StorageReadError(f"unreadable approval record in {directory}: {exc}") from exc

    @staticmethod
    def _digest(directory: Path) -> str:
        return approval_digest({name: _read_file(directory / name) for name in DOCUMENTS})

    def approve(self, project: Path, ident: str) -> PublishResult:
        guard.check_writable(project, self)
        directory = self._require_dir(project, ident)
        record = {"digest": self._digest(directory), "at": date.today().isoformat()}
        (directory / APPROVAL_FILE).write_text(json.dumps(record) + "\n", encoding="utf-8")
        return PublishResult("committed")

    def invalidate_approval(self, project: Path, ident: str) -> None:
        self.control_delete(project, ident, "approval")

    def _approval_problem(self, directory: Path) -> str:
        try:
            record = self._approval(directory)
            if record is None:
                return "the design has no recorded approval (`ticket approve`)"
            if record["digest"] != self._digest(directory):
                return "the design changed since it was approved"
        except (StorageReadError, ValueError) as exc:
            return f"the approval cannot be verified: {exc}"
        return ""

    def verify_approval(self, project: Path, ident: str) -> list[str]:
        directory = self.ticket_dir(project, check_ident(ident))
        if directory is None:
            return [f"no ticket directory for {ident!r}"]
        problem = self._approval_problem(directory)
        return [problem] if problem else []

    def preflight(self, project: Path, ident: str, phase: str) -> list[str]:
        if phase not in PHASES:
            raise InvalidIdentifier(f"unknown preflight phase {phase!r}")
        return self.verify_approval(project, ident)

    def approval_key(self, directory: Path, fields: dict[str, str]) -> str:
        try:
            record = self._approval(directory)
        except StorageReadError:
            return ""
        return "" if record is None else record["digest"]

    def drift_since(self, checkout: Path, directory: Path, commit: str) -> str:
        return self._approval_problem(directory)

    def approval_drift(self, project: Path, ident: str) -> str:
        problems = self.verify_approval(project, ident)
        return problems[0] if problems else ""

    # ── persistence: there is none beyond the files ───────────────────────

    def save_record(self, project: Path, directory: Path, slug: str, name: str) -> None:
        """The file is the storage."""
        guard.check_writable(project, self)

    def unsaved_record(self, project: Path, branch: str, slug: str, name: str) -> bool:
        return False

    def publish(self, project: Path, ident: str, event: str, *, push: bool = False) -> PublishResult:
        check_ident(ident)
        if event:
            guard.check_writable(project, self)
            self._require_dir(project, ident)
        return PublishResult("nothing")

    def fetch(self, project: Path, ident: str) -> FetchResult:
        check_ident(ident)
        return FetchResult("no-remote")

    # ── lifecycle ─────────────────────────────────────────────────────────

    def close_stage(self, project: Path, slug: str, outcome: str) -> None:
        """Nothing goes into the delivery commit."""
        check_ident(slug)
        if outcome not in OUTCOMES:
            raise InvalidIdentifier(f"unknown close outcome {outcome!r}")

    def close_finalize(self, project: Path, slug: str, outcome: str) -> None:
        """Move the ticket into its archive once the close is durable."""
        check_ident(slug)
        if outcome not in OUTCOMES:
            raise InvalidIdentifier(f"unknown close outcome {outcome!r}")
        root = self._writable_root(project)
        source = root / slug
        folder = layout.COMPLETED if outcome == "delivered" else outcome
        target = root / folder / slug
        if not source.is_dir():
            return
        if target.exists():
            shutil.rmtree(target)  # an earlier close of a since-reopened ticket
        target.parent.mkdir(parents=True, exist_ok=True)
        source.rename(target)
        text = _read_file(target / "status.md")
        if text is not None:
            status = "done" if outcome == "delivered" else outcome
            (target / "status.md").write_text(layout.stamp_status(text, status), encoding="utf-8")
        (target / layout.REFINE_MARKER).unlink(missing_ok=True)

    def reopen(
        self, project: Path, slug: str, stub: str, *, delivered: bool, push: bool
    ) -> None:
        check_ident(slug)
        guard.check_writable(project, self)
        directory = self._writable_root(project) / slug
        found = self._archive_dir(project, slug)
        main = worktrees.main_project_dir(project)
        exists = gitio.git(project, "rev-parse", "--verify", "--quiet", "refs/heads/main", check=False)
        base = "main" if exists.returncode == 0 else gitio.git(main, "rev-parse", "HEAD").stdout.strip()
        worktrees.create(project, f"ticket/{slug}", base)
        if found is not None:
            shutil.copytree(found[0], directory, dirs_exist_ok=True)
        directory.mkdir(parents=True, exist_ok=True)
        for stale in (APPROVAL_FILE, *layout.REVIEW_RECORDS):
            (directory / stale).unlink(missing_ok=True)
        text = _read_file(directory / "status.md") or stub
        (directory / "status.md").write_text(layout.stamp_status(text, "solution"), encoding="utf-8")
        if found is not None:
            shutil.rmtree(found[0])

    def import_member(self, project: Path, slug: str, rev: str) -> None:
        """Every checkout already sees the one local copy."""
        check_ident(slug)

    # ── migration ─────────────────────────────────────────────────────────

    def enumerate_closed(self, project: Path) -> list[ClosedTicket]:
        root = self.root(project)
        return [
            ticket
            for folder in CLOSED_FOLDERS
            for ticket in directory_tickets(root / folder, folder)
        ]

    # ── guards ────────────────────────────────────────────────────────────

    def dirty_state(self, project: Path) -> list[str]:
        return []

    def classify_path(self, project: Path, path: str) -> str | None:
        try:
            resolved = Path(path).resolve()
            inside = resolved.is_relative_to(self.root(project).resolve())
        except (OSError, ValueError, RuntimeError):
            return None
        return "ticket" if inside and resolved.suffix.lower() == ".md" else None

    def guard_push(self, repo: Path, args: tuple[str, ...]) -> None:
        push_guard.check(repo, args)
