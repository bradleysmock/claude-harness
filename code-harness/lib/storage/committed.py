"""The `committed` backend: tickets are files under `.tickets/`, committed to the
ticket's branch and archived into `completed/` by the delivery squash."""
from __future__ import annotations

import re
import subprocess
from collections.abc import Callable
from datetime import date
from pathlib import Path
from typing import Any

from lib import gitio, ledger_events, ticket_deps, worktrees
from lib.storage import guard, layout
from lib.storage.base import (
    CLOSED_FOLDERS,
    OUTCOMES,
    PHASES,
    STATUSES,
    Capabilities,
    ClosedTicket,
    FetchResult,
    InvalidIdentifier,
    PublishResult,
    StorageError,
    StorageReadError,
    TicketRef,
    check_document,
    check_ident,
    contained,
)
from lib.storage.digest import DOCUMENTS

_SHA = re.compile(r"^[0-9a-f]{7,64}$")
_REV = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_./^~{}@-]*$")
_VERDICT_KEY = re.compile(r"verdict\.([a-z][a-z-]*)")
_FIELD_RULES: dict[str, re.Pattern[str]] = {
    "title": re.compile(r"[^\r\n]{1,200}"),
    "type": re.compile(r"(bug|feature|refactor|generic)( \(inferred\))?"),
    "effort": re.compile(r"small|medium|large"),
    "milestone": re.compile(r"[A-Za-z0-9._-]{0,40}"),
    "source": re.compile(r"[A-Za-z0-9._-]{0,40}"),
    "external_id": re.compile(r"[A-Za-z0-9._#/:-]{0,200}"),
    "depends-on": re.compile(r"(\d{4}(\s*,\s*\d{4})*)?"),
}
_VERDICTS = ("PASS", "WARN", "BLOCK")
CONTROL_KEYS = ("status", "approval", "marker.refine-touched", "verdict.<name>", *_FIELD_RULES)


def _read_file(path: Path) -> str | None:
    """File text, None when absent, `StorageReadError` for anything else."""
    try:
        return path.read_text(encoding="utf-8")
    except (FileNotFoundError, NotADirectoryError):
        return None
    except (OSError, UnicodeDecodeError) as exc:
        raise StorageReadError(f"cannot read {path}: {exc}") from exc


def _children(directory: Path) -> list[Path]:
    try:
        return sorted(directory.iterdir())
    except (FileNotFoundError, NotADirectoryError):
        return []
    except OSError as exc:
        raise StorageReadError(f"cannot list {directory}: {exc}") from exc


def directory_tickets(root: Path, folder: str) -> list[ClosedTicket]:
    """The ticket directories directly under `root`, read as bytes. A symlink
    anywhere inside is refused: a migration must not follow it."""
    found: list[ClosedTicket] = []
    for child in _children(root):
        if not child.is_dir() or not child.name[:4].isdigit():
            continue
        files: dict[str, bytes] = {}
        for path in sorted(child.rglob("*")):
            if path.is_symlink() or child.is_symlink():
                raise StorageReadError(f"refusing to migrate a symlink: {path}")
            if path.is_file():
                files[path.relative_to(child).as_posix()] = path.read_bytes()
        found.append(ClosedTicket(child.name, folder, files))
    return found


def ledger_archives(project: Path, ref: str) -> list[ClosedTicket]:
    """The cancelled and abandoned tickets archived at ledger revision `ref`."""
    found: list[ClosedTicket] = []
    for folder in CLOSED_FOLDERS[1:]:
        listing = gitio.git(
            project, "ls-tree", "-r", "-z", "--name-only", "--full-tree", ref, "--",
            f"{folder}/", check=False,
        )
        if listing.returncode != 0:
            raise StorageReadError(f"cannot list {ref}: {listing.stderr.strip()}")
        files: dict[str, dict[str, bytes]] = {}
        for path in filter(None, listing.stdout.split("\0")):
            _, slug, rel = path.split("/", 2)
            files.setdefault(slug, {})[rel] = gitio.blob_bytes(project, f"{ref}:{path}")
        found += [ClosedTicket(slug, folder, docs) for slug, docs in sorted(files.items())]
    return found


class CommittedStorage:
    name = "committed"
    capabilities = Capabilities(may_publish_documents=True, untrusted_documents=False)
    ledger = gitio.SHARED_LEDGER

    # ── ledger ────────────────────────────────────────────────────────────

    def ledger_read(self, project: Path) -> list[dict]:
        try:
            return gitio.ledger_read(project, self.ledger)
        except gitio.LedgerReadError as exc:
            raise StorageReadError(str(exc)) from exc

    def guard_records(self, project: Path) -> list[dict]:
        """The events that can forbid writing: always the shared ledger's."""
        return self.ledger_read(project)

    def ledger_fetch(self, project: Path) -> bool:
        if not gitio.uses_remote(project, self.ledger):
            return True
        return gitio.fetch_ledger(project, self.ledger, timeout=guard.FETCH_TIMEOUT_SECONDS)

    def ledger_append(
        self,
        project: Path,
        build: Callable[[list[dict]], tuple[list[dict], Any]],
        *,
        push: bool = True,
        max_retries: int = 5,
    ) -> Any:
        guard.check_writable(project, self)

        def checked(records: list[dict]) -> tuple[list[dict], Any]:
            guard.check_records(project, records)
            return build(records)

        return gitio.ledger_append(
            project, checked, push=push, max_retries=max_retries, ledger=self.ledger
        )

    def ledger_close(
        self, project: Path, event: dict, docs: dict[str, str], *, push: bool = True
    ) -> None:
        """Record a cancel/abandon and archive its documents on the ledger branch
        in one transaction. Idempotent by `(event, number)`."""
        guard.check_writable(project, self)
        kind, number, slug = event["event"], event["number"], f"{event['number']:04d}-{event['slug']}"

        def mutate(records: list[dict]):
            guard.check_records(project, records)
            if any(r.get("event") == kind and r.get("number") == number for r in records):
                return None, None, ""
            text = "".join(gitio.dump_line(r) for r in records + [event])
            updates = {gitio.LEDGER_FILE: text}
            for rel, content in docs.items():
                updates[f"{kind}/{slug}/{rel}"] = content
            return updates, None, f"chore(harness-tickets): {kind} {number:04d}"

        gitio.ledger_txn(project, mutate, push_remote=push, ledger=self.ledger)

    def ensure_ledger(self, project: Path, *, push: bool = True) -> None:
        gitio.ensure_ledger(project, push=push, ledger=self.ledger)

    # ── reads (never the network) ─────────────────────────────────────────

    def has_tickets(self, project: Path) -> bool:
        return layout.tickets_root(project).is_dir()

    def list_refs(self, project: Path, escaped: list[str] | None = None) -> list[TicketRef]:
        """Every ticket directory in `project`'s own tree, active then completed.

        A directory resolving outside the ticket root raises, unless the caller
        passes `escaped` to collect such names and carry on without them."""
        root = layout.tickets_root(project)
        refs: list[TicketRef] = []
        for base, completed in ((root, False), (layout.completed_root(project), True)):
            for child in _children(base):
                if child.name in (layout.COMPLETED, layout.LOCAL, layout.GITHUB) or child.name.startswith((".", "_")):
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

    def find(self, project: Path, ident: str) -> TicketRef | None:
        """The one directory matching `ident` in `project`'s tree, active first."""
        check_ident(ident)
        refs = self.list_refs(project)
        for completed in (False, True):
            matches = [r for r in refs if r.completed is completed and r.slug.startswith(ident)]
            exact = [r for r in matches if r.slug == ident]
            if exact:
                return exact[0]
            if len(matches) > 1:
                raise StorageError(f"ambiguous ticket id {ident!r}: {[r.slug for r in matches]}")
            if matches:
                return matches[0]
        return None

    def worktree_dir(self, project: Path, checkout: Path, slug: str) -> Path:
        """`slug`'s directory inside `checkout` (nesting-aware)."""
        return layout.join_ticket_dir(checkout, worktrees.project_offset(project), slug)

    def status_dir(self, project: Path, checkout: Path, slug: str) -> Path:
        """Where an in-flight ticket's files are, given its code checkout."""
        return self.worktree_dir(project, checkout, slug)

    def approval_key(self, directory: Path, fields: dict[str, str]) -> str:
        """What identifies the recorded approval; "" when there is none."""
        return fields.get("approved-commit", "")

    def ticket_dir(self, project: Path, ident: str) -> Path | None:
        """The authoritative working copy: the ticket's worktree when one is
        checked out, else `project`'s own active or completed directory."""
        check_ident(ident)
        if self._in_batch_checkout(project):
            # A batch works in its integration checkout, not the members' own.
            local = self.find(project, ident)
            if local is not None and not local.completed:
                return local.path
        if self._in_git(project):
            adopted = self._adopted_dir(project, ident)
            if adopted is not None:
                return adopted
            for slug in self._branch_slugs(project, ident):
                # The one worktree lookup: it also finds a detached (mid-rebase) one.
                checkout = worktrees.find(project, f"ticket/{slug}")
                if checkout is None:
                    continue
                candidate = self.worktree_dir(project, checkout, slug)
                if candidate.is_dir():
                    return contained(candidate, candidate.parent)
        ref = self.find(project, ident)
        return None if ref is None else ref.path

    def _adopted_dir(self, project: Path, ident: str) -> Path | None:
        """An open ticket's copy on its preferred branch (ticket 0108): the first
        branch, latest adoption first, whose worktree holds the status. The
        ledger is read only when more than one local branch carries the number,
        or when the only one's worktree has no directory under its own slug;
        an unreadable ledger then raises."""
        number = ident[:4]
        slugs = self._branch_slugs(project, number)
        if len(slugs) == 1:
            checkout = worktrees.find(project, f"ticket/{slugs[0]}")
            if checkout is None or self.worktree_dir(project, checkout, slugs[0]).is_dir():
                return None
        if not slugs:
            return None
        records = self.ledger_read(project)
        num = int(number)
        full = ledger_events.full_slug(records, num)
        if full is None or ident not in (number, full) or not ledger_events.is_open(records, num):
            return None
        check_ident(full)  # it came from the shared ledger and is joined into paths
        for branch in ledger_events.ticket_branches(records, num):
            checkout = worktrees.find(project, branch)
            if checkout is None:
                continue
            for candidate in (self.status_dir(project, checkout, full),
                              layout.join_ticket_dir(checkout, Path("."), full)):
                if (candidate / "status.md").is_file():
                    return contained(candidate, candidate.parent)
        return None

    @staticmethod
    def _branch_slugs(project: Path, ident: str) -> list[str]:
        """Slugs of the local ticket branches matching `ident`."""
        listing = gitio.git(
            project, "for-each-ref", "--format=%(refname)", "refs/heads/ticket/", check=False
        )
        if listing.returncode != 0:
            raise StorageReadError(f"cannot list ticket branches: {listing.stderr.strip()}")
        slugs = [ref.removeprefix("refs/heads/ticket/") for ref in listing.stdout.splitlines()]
        return [s for s in slugs if s == ident or s.startswith(f"{ident}-")]

    def _marker(self, project: Path, ident: str) -> str | None:
        """The refine marker. It gates delivery, so "cannot look" is never
        "absent": with no worktree it is read from the ticket's branch."""
        check_ident(ident)
        if self._in_git(project) and not self._in_batch_checkout(project):
            slugs = self._branch_slugs(project, ident)
            if len(slugs) == 1 and worktrees.find(project, f"ticket/{slugs[0]}") is None:
                return self.read_at(project, f"ticket/{slugs[0]}", slugs[0], layout.REFINE_MARKER)
        directory = self.ticket_dir(project, ident)
        if directory is None:
            raise StorageReadError(f"cannot locate ticket {ident!r} to read its refine marker")
        return _read_file(contained(directory / layout.REFINE_MARKER, directory))

    @staticmethod
    def _in_batch_checkout(project: Path) -> bool:
        head = gitio.git(project, "symbolic-ref", "--quiet", "--short", "HEAD", check=False)
        return head.returncode == 0 and head.stdout.startswith("batch/")

    @staticmethod
    def _in_git(project: Path) -> bool:
        return gitio.git(project, "rev-parse", "--git-dir", check=False).returncode == 0

    def read(self, project: Path, ident: str, name: str) -> str | None:
        check_document(name)
        ref = self.find(project, ident)
        if ref is None:
            return None
        return _read_file(contained(ref.path / name, layout.tickets_root(project)))

    def read_at(self, project: Path, rev: str, slug: str, name: str) -> str | None:
        """`name` as committed at `rev`, looking in the active then the completed
        location. Paths are cwd-relative so nested projects resolve."""
        check_ident(slug)
        check_document(name)
        if not _REV.match(rev):
            raise InvalidIdentifier(f"invalid revision {rev!r}")
        for rel in (
            f"{layout.TICKETS_DIR}/{slug}/{name}",
            f"{layout.TICKETS_DIR}/{layout.COMPLETED}/{slug}/{name}",
        ):
            listing = gitio.git(project, "ls-tree", rev, "--", rel, check=False)
            if listing.returncode != 0:
                raise StorageReadError(f"cannot read revision {rev!r}: {listing.stderr.strip()}")
            if listing.stdout.strip():
                return self._blob(project, f"{rev}:./{rel}")
        return None

    def slug_at(self, project: Path, rev: str, number: str) -> str | None:
        """The slug of ticket `number` as of `rev`, or None."""
        if not _REV.match(rev) or not number.isdigit():
            raise InvalidIdentifier(f"invalid revision or ticket number: {rev!r} {number!r}")
        for base in (layout.TICKETS_DIR, f"{layout.TICKETS_DIR}/{layout.COMPLETED}"):
            listing = gitio.git(project, "ls-tree", "--name-only", rev, "--", f"{base}/", check=False)
            if listing.returncode != 0:
                raise StorageReadError(f"cannot read revision {rev!r}: {listing.stderr.strip()}")
            for line in listing.stdout.splitlines():
                name = line.rsplit("/", 1)[-1]
                if name.startswith(f"{number}-"):
                    return name
        return None

    @staticmethod
    def _blob(project: Path, spec: str) -> str:
        try:
            proc = gitio.git(project, "cat-file", "blob", spec, check=False)
        except UnicodeDecodeError as exc:
            raise StorageReadError(f"{spec} is not valid UTF-8") from exc
        if proc.returncode != 0:
            raise StorageReadError(f"cannot read {spec}: {proc.stderr.strip()}")
        return proc.stdout

    def documents(self, project: Path, slug: str, branch: str) -> dict[str, str]:
        """Every document of `slug` (relpath → text): from its worktree if checked
        out, else from its branch. Empty when neither exists."""
        check_ident(slug)
        checkout = worktrees.find(project, branch)
        directory = None if checkout is None else self.worktree_dir(project, checkout, slug)
        if directory is not None and directory.is_dir():
            return self._tree(directory)
        exists = gitio.git(project, "rev-parse", "--verify", "--quiet", f"{branch}^{{commit}}", check=False)
        if exists.returncode != 0:
            return {}
        prefix = f"{layout.TICKETS_DIR}/{slug}/"
        listing = gitio.git(project, "ls-tree", "-r", "--name-only", branch, "--", prefix, check=False)
        if listing.returncode != 0:
            raise StorageReadError(f"cannot list {branch}: {listing.stderr.strip()}")
        return {
            rel[len(prefix):]: self._blob(project, f"{branch}:./{rel}")
            for rel in listing.stdout.splitlines()
            if rel.startswith(prefix)
        }

    @staticmethod
    def _tree(directory: Path) -> dict[str, str]:
        docs: dict[str, str] = {}
        for path in sorted(directory.rglob("*")):
            if path.is_file():
                text = _read_file(contained(path, directory))
                if text is not None:
                    docs[path.relative_to(directory).as_posix()] = text
        return docs

    def archived_documents(self, project: Path, slug: str) -> tuple[dict[str, str], bool]:
        """A closed ticket's documents, and whether it was delivered: from
        `completed/`, else from the ledger branch's cancel/abandon archive."""
        check_ident(slug)
        completed = layout.completed_dir(project, slug)
        if completed.is_dir():
            return self._tree(completed), True
        ref = gitio.ledger_ref_name(project, gitio.uses_remote(project, self.ledger), self.ledger)
        if ref is None:
            return {}, False
        for event in ("cancelled", "abandoned"):
            prefix = f"{event}/{slug}/"
            listing = gitio.git(
                project, "ls-tree", "-r", "--name-only", "--full-tree", ref, "--", prefix, check=False
            )
            if listing.returncode != 0:
                raise StorageReadError(f"cannot list {ref}: {listing.stderr.strip()}")
            docs = {
                rel[len(prefix):]: self._blob(project, f"{ref}:{rel}")
                for rel in listing.stdout.splitlines()
                if rel.startswith(prefix)
            }
            if docs:
                return docs, False
        return {}, False

    # ── working copy ──────────────────────────────────────────────────────

    def materialize_claim(self, project: Path, slug: str, stub: str, *, push: bool) -> None:
        """Branch `ticket/<slug>`, its worktree, and the `claimed` stub — all on
        the branch. Idempotent: a stub already there is not rewritten."""
        check_ident(slug)
        worktree = worktrees.create(project, f"ticket/{slug}", "HEAD")
        ticket_dir = self.worktree_dir(project, worktree, slug)
        if (ticket_dir / "status.md").exists():
            return
        ticket_dir.mkdir(parents=True, exist_ok=True)
        (ticket_dir / "status.md").write_text(stub, encoding="utf-8")
        pathspec = ticket_dir.relative_to(worktree).as_posix() + "/"
        gitio.git(worktree, "add", "--", pathspec)
        gitio.commit(worktree, f"chore(ticket): {slug[:4]} claim")
        if push and gitio.has_remote(project):
            gitio.push_current_branch(worktree)

    def discard_claim(self, project: Path, slug: str) -> None:
        """Undo a failed claim's state (ticket 0103): the stub lives on the
        branch, which the caller removes, so there is nothing else to undo."""
        check_ident(slug)

    def sync(self, project: Path, ident: str) -> tuple[str, ...] | None:
        """The working copy is the committed copy: nothing to refresh."""
        check_ident(ident)
        return None

    def brief(self, project: Path, ident: str, name: str) -> str | None:
        check_document(name)
        directory = self.ticket_dir(project, ident)
        if directory is None:
            return None
        return _read_file(contained(directory / name, directory))

    # ── control state ─────────────────────────────────────────────────────

    def _require_dir(self, project: Path, ident: str) -> Path:
        directory = self.ticket_dir(project, ident)
        if directory is None:
            raise FileNotFoundError(f"no ticket directory for {ident!r}")
        return directory

    def _status_text(self, directory: Path) -> str:
        text = _read_file(contained(directory / "status.md", directory))
        if text is None:
            raise StorageReadError(f"{directory} has no status.md")
        return text

    @staticmethod
    def _field_name(key: str) -> str:
        verdict = _VERDICT_KEY.fullmatch(key)
        if verdict:
            return f"verdict-{verdict.group(1)}"
        if key == "status" or key in _FIELD_RULES:
            return key
        raise InvalidIdentifier(f"unknown control key {key!r}; expected one of {CONTROL_KEYS}")

    def _checked_field(self, key: str, value: str) -> str:
        """The `status.md` field `key` writes, once `value` is valid for it."""
        name = self._field_name(key)
        if key == "status":
            valid = value in STATUSES
        elif name.startswith("verdict-"):
            valid = value in _VERDICTS
        else:
            valid = _FIELD_RULES[key].fullmatch(value) is not None
        if not valid:
            raise InvalidIdentifier(f"invalid value for {key!r}: {value!r}")
        return name

    def control_get(self, project: Path, ident: str, key: str) -> str | None:
        if key == "marker.refine-touched":
            return self._marker(project, ident)
        if key != "approval":
            key = self._field_name(key)
        directory = self.ticket_dir(project, ident)
        if directory is None:
            return None
        fields = layout.parse_fields(self._status_text(directory))
        if key == "approval":
            commit = fields.get("approved-commit", "")
            return f"{fields.get('approved-at', '')} {commit}".strip() or None
        return fields.get(key)

    def control_set(self, project: Path, ident: str, key: str, value: str) -> None:
        if key == "approval":
            raise InvalidIdentifier("approval is written only by `approve`")
        if key == "marker.refine-touched":
            guard.check_writable(project, self)
            directory = self._require_dir(project, ident)
            target = contained(directory / layout.REFINE_MARKER, directory)
            target.write_text(value if value.endswith("\n") else f"{value}\n", encoding="utf-8")
            return
        name = self._checked_field(key, value)
        guard.check_writable(project, self)
        directory = self._require_dir(project, ident)
        if key == "depends-on":
            self._check_dependencies(project, directory, value)
        text = self._status_text(directory)
        if key == "status":
            text = layout.stamp_status(text, value)
        else:
            text = layout.rewrite_field(text, name, value)
        (directory / "status.md").write_text(text, encoding="utf-8")

    def _check_dependencies(self, project: Path, directory: Path, value: str) -> None:
        number = directory.name[:4]
        status = layout.parse_fields(self._status_text(directory)).get("status", "")
        proposed = ticket_deps.TicketInfo(
            number=number,
            status=status,
            depends_on=tuple(part.strip() for part in value.split(",") if part.strip()),
        )
        infos = ticket_deps.load_project_statuses(project)
        infos[number] = proposed
        ticket_deps.assert_acyclic(ticket_deps.build_graph(infos))

    def control_delete(self, project: Path, ident: str, key: str) -> None:
        name = None if key in ("approval", "marker.refine-touched") else self._field_name(key)
        if name == "status":
            raise InvalidIdentifier("status cannot be deleted")
        guard.check_writable(project, self)
        directory = self._require_dir(project, ident)
        if key == "marker.refine-touched":
            contained(directory / layout.REFINE_MARKER, directory).unlink(missing_ok=True)
            return
        text = self._status_text(directory)
        for field in ("approved-at", "approved-commit") if key == "approval" else (name,):
            text = layout.remove_field(text, str(field))
        (directory / "status.md").write_text(text, encoding="utf-8")

    def set_status(self, project: Path, ident: str, status: str, *, push: bool = False) -> str:
        """Stamp `status` in `project`'s own tree and commit it there."""
        if status not in STATUSES:
            raise InvalidIdentifier(f"unknown status {status!r}; expected one of {STATUSES}")
        guard.check_writable(project, self)
        ref = self.find(project, ident)
        if ref is None:
            raise FileNotFoundError(f"no ticket directory for {ident!r}")
        status_md = contained(ref.path / "status.md", layout.tickets_root(project))
        text = layout.stamp_status(self._status_text(ref.path), status)
        status_md.write_text(text, encoding="utf-8")
        number = layout.parse_fields(text).get("ticket", ident)
        gitio.git(project, "add", "--", str(ref.path.relative_to(project)))
        subject = f"chore(ticket): {number} → {status}"
        gitio.commit(project, subject)
        if push:
            gitio.push_current_branch(project)
        return subject

    # ── review records ────────────────────────────────────────────────────

    def save_record(self, project: Path, directory: Path, slug: str, name: str) -> None:
        """Commit exactly that one file on the checkout it sits in."""
        guard.check_writable(project, self)
        checkout = self._checkout_of(directory)
        rel = (directory / name).relative_to(checkout).as_posix()
        gitio.git(checkout, "add", "--", rel)
        staged = gitio.git(checkout, "diff", "--cached", "--quiet", "--", rel, check=False)
        if staged.returncode not in (0, 1):
            raise StorageReadError(f"git diff failed: {staged.stderr.strip()}")
        if staged.returncode == 1:
            gitio.commit(checkout, f"chore(ticket): {slug[:4]} review record", "--", rel)

    def unsaved_record(self, project: Path, branch: str, slug: str, name: str) -> bool:
        """Whether the working copy of the record differs from the branch's."""
        checkout = worktrees.find(project, branch)
        if checkout is None:
            return False  # reads then come from the branch itself
        directory = self.worktree_dir(project, checkout, slug)
        rel = (directory / name).relative_to(checkout).as_posix()
        status = gitio.git(checkout, "status", "--porcelain", "--ignored", "--", rel, check=False)
        if status.returncode != 0:
            raise StorageReadError(f"git status failed: {status.stderr.strip()}")
        return bool(status.stdout.strip())

    # ── persistence ───────────────────────────────────────────────────────

    @staticmethod
    def _checkout_of(directory: Path) -> Path:
        """The project dir a ticket directory belongs to."""
        parent = directory.parent
        if parent.name == layout.COMPLETED:
            parent = parent.parent
        return parent.parent

    def publish(self, project: Path, ident: str, event: str, *, push: bool = False) -> PublishResult:
        """Commit this ticket's directory (and nothing else) as `event`, then
        optionally push the branch. A bare publish (no event) is a checkpoint
        for backends whose files do not travel with a branch: nothing here."""
        if not event.strip():
            check_ident(ident)
            return PublishResult("nothing")
        guard.check_writable(project, self)
        directory = self._require_dir(project, ident)
        checkout = self._checkout_of(directory)
        rel = directory.relative_to(checkout).as_posix()
        gitio.git(checkout, "add", "-A", "--", rel)
        staged = gitio.git(checkout, "diff", "--cached", "--quiet", "--", rel, check=False)
        if staged.returncode not in (0, 1):
            raise StorageReadError(f"git diff failed: {staged.stderr.strip()}")
        committed = staged.returncode == 1
        if committed:
            gitio.commit(checkout, event, "--", rel)
        if push and gitio.has_remote(checkout):
            if not gitio.push_current_branch(checkout):
                return PublishResult("rejected", "the remote rejected the push")
            return PublishResult("pushed")
        return PublishResult("committed" if committed else "nothing")

    def fetch(self, project: Path, ident: str) -> FetchResult:
        """Fast-forward the ticket's checkout from origin, or change nothing."""
        checkout = self._checkout_of(self._require_dir(project, ident))
        if not gitio.has_remote(checkout):
            return FetchResult("no-remote")
        branch = gitio.git(checkout, "rev-parse", "--abbrev-ref", "HEAD").stdout.strip()
        fetched = gitio.git(checkout, "fetch", "origin", branch, check=False)
        if fetched.returncode != 0:
            listing = gitio.git(checkout, "ls-remote", "origin", f"refs/heads/{branch}", check=False)
            if listing.returncode == 0 and not listing.stdout.strip():
                return FetchResult("unchanged", detail="the branch is not on the remote")
            return FetchResult("offline", detail=fetched.stderr.strip())
        head = gitio.git(checkout, "rev-parse", "HEAD").stdout.strip()
        remote = gitio.git(checkout, "rev-parse", "FETCH_HEAD").stdout.strip()
        if self._is_ancestor(checkout, remote, head):
            return FetchResult("unchanged")
        if not self._is_ancestor(checkout, head, remote):
            return FetchResult("diverged", detail=f"{branch} and origin have both moved")
        if gitio.git(checkout, "status", "--porcelain", "--untracked-files=no").stdout.strip():
            return FetchResult("dirty", detail="uncommitted changes in the checkout")
        merged = gitio.git(checkout, "merge", "--ff-only", "--quiet", remote, check=False)
        if merged.returncode != 0:
            return FetchResult("dirty", detail=merged.stderr.strip())
        changed = gitio.git(checkout, "diff", "--name-only", head, remote).stdout.split()
        return FetchResult("updated", tuple(changed))

    @staticmethod
    def _is_ancestor(checkout: Path, older: str, newer: str) -> bool:
        proc = gitio.git(checkout, "merge-base", "--is-ancestor", older, newer, check=False)
        if proc.returncode not in (0, 1):
            raise StorageReadError(f"git merge-base failed: {proc.stderr.strip()}")
        return proc.returncode == 0

    def preflight(self, project: Path, ident: str, phase: str) -> list[str]:
        """Committed tickets travel with their branch: nothing extra to check."""
        check_ident(ident)
        if phase not in PHASES:
            raise InvalidIdentifier(f"unknown preflight phase {phase!r}")
        return []

    def approve(self, project: Path, ident: str) -> PublishResult:
        """Record approval of the design at the branch's current HEAD."""
        guard.check_writable(project, self)
        directory = self._require_dir(project, ident)
        checkout = self._checkout_of(directory)
        head = gitio.git(checkout, "rev-parse", "HEAD").stdout.strip()
        text = self._status_text(directory)
        text = layout.rewrite_field(text, "approved-at", date.today().isoformat())
        text = layout.rewrite_field(text, "approved-commit", head)
        (directory / "status.md").write_text(text, encoding="utf-8")
        rel = (directory / "status.md").relative_to(checkout).as_posix()
        gitio.git(checkout, "add", "--", rel)
        gitio.commit(checkout, f"chore(ticket): {directory.name[:4]} approved", "--", rel)
        if not gitio.has_remote(checkout):
            return PublishResult("committed")
        if not gitio.push_current_branch(checkout):
            return PublishResult("rejected", "the approval is committed but the push was rejected")
        return PublishResult("pushed")

    def verify_approval(self, project: Path, ident: str) -> list[str]:
        """No halt in build or delivery: only the watcher gates on approval."""
        check_ident(ident)
        return []

    def invalidate_approval(self, project: Path, ident: str) -> None:
        """Nothing: the watcher's content-drift check already covers a revision."""
        check_ident(ident)

    def approval_drift(self, project: Path, ident: str) -> str:
        """Empty when the design is unchanged since approval; otherwise why not.
        Any git failure reads as "not approved"."""
        directory = self.ticket_dir(project, ident)
        if directory is None:
            return "no ticket directory"
        fields = layout.parse_fields(self._status_text(directory))
        return self.drift_since(
            self._checkout_of(directory), directory, fields.get("approved-commit", "")
        )

    def drift_since(self, checkout: Path, directory: Path, commit: str) -> str:
        if not _SHA.match(commit):
            return "approved-commit is not a valid SHA"
        ancestor = subprocess.run(
            ["git", "-C", str(checkout), "merge-base", "--is-ancestor", commit, "HEAD"],
            capture_output=True,
            check=False,
        )
        if ancestor.returncode != 0:
            return "approved-commit is not an ancestor of the branch's current HEAD"
        try:
            paths = [str((directory / name).relative_to(checkout)) for name in DOCUMENTS]
        except ValueError:
            return "ticket directory is not inside its own worktree"
        diff = subprocess.run(
            ["git", "-C", str(checkout), "diff", "--quiet", commit, "HEAD", "--", *paths],
            capture_output=True,
            check=False,
        )
        return "" if diff.returncode == 0 else "design files changed since approval (content drift)"

    # ── lifecycle ─────────────────────────────────────────────────────────

    def close_stage(self, project: Path, slug: str, outcome: str) -> None:
        """Fold a ticket into the pending delivery commit: move its (staged)
        directory into `completed/`, stamp `done`, drop the refine marker, and
        restage. Cancel/abandon stage nothing — their documents go to the ledger
        branch in `ledger_close`. Idempotent."""
        check_ident(slug)
        if outcome not in OUTCOMES:
            raise InvalidIdentifier(f"unknown close outcome {outcome!r}")
        if outcome != "delivered":
            return
        layout.completed_root(project).mkdir(parents=True, exist_ok=True)
        src = layout.active_dir(project, slug)
        dst = layout.completed_dir(project, slug)
        if src.is_dir() and not dst.exists():
            src.rename(dst)
        status_md = dst / "status.md"
        text = _read_file(status_md)
        if text is not None:
            status_md.write_text(layout.stamp_status(text, "done"), encoding="utf-8")
        (dst / layout.REFINE_MARKER).unlink(missing_ok=True)
        # OS mv + `rm --cached` + `add`: never `git mv`, which is unsound against
        # the index `merge --squash` / `cherry-pick -n` leaves.
        gitio.git(project, "rm", "-r", "--cached", "--", f"{layout.TICKETS_DIR}/{slug}/", check=False)
        gitio.git(project, "add", "--", f"{layout.TICKETS_DIR}/{layout.COMPLETED}/{slug}/")

    def close_finalize(self, project: Path, slug: str, outcome: str) -> None:
        """After the push: the squash commit already holds everything."""
        check_ident(slug)

    def reopen(
        self, project: Path, slug: str, stub: str, *, delivered: bool, push: bool
    ) -> None:
        """A fresh branch off main holding the archived documents at `solution`.
        A rejected push removes the new branch and raises."""
        check_ident(slug)
        guard.check_writable(project, self)
        branch = f"ticket/{slug}"
        docs, _ = self.archived_documents(project, slug)
        publish = push and gitio.has_remote(project)
        remote_sha = self._remote_branch_sha(project, branch) if publish else ""
        local_main = gitio.git(
            project, "rev-parse", "--verify", "--quiet", "refs/heads/main", check=False
        )
        base = "main"
        if local_main.returncode != 0:
            base = gitio.git(worktrees.main_project_dir(project), "rev-parse", "HEAD").stdout.strip()
        worktree = worktrees.create(project, branch, base)
        ticket_dir = self.worktree_dir(project, worktree, slug)
        ticket_dir.mkdir(parents=True, exist_ok=True)
        if not docs:
            (ticket_dir / "status.md").write_text(stub, encoding="utf-8")
        for rel, content in docs.items():
            if rel in layout.REVIEW_RECORDS:
                continue  # the earlier delivery's review does not cover this one
            check_document(rel)
            target = contained(ticket_dir / rel, ticket_dir)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(content, encoding="utf-8")
        status_md = ticket_dir / "status.md"
        text = _read_file(status_md) or "status: solution\n"
        status_md.write_text(layout.stamp_status(text, "solution"), encoding="utf-8")
        gitio.git(worktree, "add", "-A")
        gitio.commit(worktree, f"chore(ticket): {slug[:4]} → solution (reopened)")
        if not publish:
            return
        lease = (
            [f"--force-with-lease=refs/heads/{branch}:{remote_sha}"]
            if delivered and remote_sha
            else []
        )
        pushed = gitio.push(worktree, *lease, "-u", "origin", branch)
        if pushed.returncode != 0:
            gitio.git(project, "worktree", "remove", "--force", str(worktree), check=False)
            gitio.git(project, "branch", "-D", branch, check=False)
            raise RuntimeError(
                f"reopen: pushing {branch!r} was rejected, nothing was reopened: "
                f"{pushed.stderr.strip()}"
            )

    @staticmethod
    def _remote_branch_sha(project: Path, branch: str) -> str:
        """origin's tip of `branch`, or "" when it has none. Raises if unreachable."""
        listing = gitio.git(project, "ls-remote", "origin", f"refs/heads/{branch}").stdout.split()
        return listing[0] if listing else ""

    def import_member(self, project: Path, slug: str, rev: str) -> None:
        """Bring one batch member's ticket directory from `rev` into `project`."""
        check_ident(slug)
        if not _REV.match(rev):
            raise InvalidIdentifier(f"invalid revision {rev!r}")
        rel = f"{layout.TICKETS_DIR}/{slug}/"
        gitio.git(project, "checkout", rev, "--", rel)

    # ── migration ─────────────────────────────────────────────────────────

    def enumerate_closed(self, project: Path) -> list[ClosedTicket]:
        """Delivered tickets from `completed/`, cancelled and abandoned ones from
        the ledger branch."""
        found = directory_tickets(layout.completed_root(project), "completed")
        ref = gitio.ledger_ref_name(project, gitio.uses_remote(project, self.ledger), self.ledger)
        return found if ref is None else found + ledger_archives(project, ref)

    # ── guards ────────────────────────────────────────────────────────────

    def dirty_state(self, project: Path) -> list[str]:
        """Uncommitted ticket paths in `project`'s checkout, as git reports them."""
        if not layout.tickets_root(project).is_dir():
            return []
        proc = gitio.git(project, "status", "--porcelain", "--", f"{layout.TICKETS_DIR}/", check=False)
        if proc.returncode != 0:
            raise StorageReadError(f"git status failed in {project}: {proc.stderr.strip()}")
        paths = []
        for line in proc.stdout.splitlines():
            if line.strip():
                path = line[3:].strip()
                paths.append(path.rsplit(" -> ", 1)[1] if " -> " in path else path)
        return paths

    def staged_inflight(self, project: Path) -> list[str]:
        """Staged paths under an in-flight ticket directory (never `completed/`)."""
        proc = gitio.git(
            project, "diff", "--cached", "--name-only", "--", f"{layout.TICKETS_DIR}/", check=False
        )
        if proc.returncode != 0:
            return []
        inflight = re.compile(rf"^{re.escape(layout.TICKETS_DIR)}/\d{{4}}-[^/]+/")
        return [line.strip() for line in proc.stdout.splitlines() if inflight.match(line.strip())]

    def classify_path(self, project: Path, path: str) -> str | None:
        """"ticket" when `path` is a Markdown ticket artifact of `project`, else None."""
        try:
            resolved = Path(path).resolve()
        except (OSError, ValueError, RuntimeError):
            return None
        if resolved.suffix.lower() != ".md":
            return None
        return "ticket" if resolved.is_relative_to(layout.tickets_root(project).resolve()) else None

    def guard_push(self, repo: Path, args: tuple[str, ...]) -> None:
        """Committed tickets are meant to be pushed."""

    def check_writable(self, project: Path) -> None:
        guard.check_writable(project, self)
