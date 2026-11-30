#!/usr/bin/env python3
"""Review until blockers and majors are resolved, then verify (ticket 0091).

A ticket is ready only when the latest review is not blocking and covers the
current content. This module owns that rule and its records; flows do what
`next` says, and `ticket approve` and delivery call :func:`require_ready`.

    review_loop.py next <id> --loop design|code|batch --panels A,B [--members a,b]
    review_loop.py next <id> --loop <loop> --peek
    review_loop.py record <id> --loop <loop> <token> <report-file>...
    review_loop.py grant <id> --loop <loop> --by lead|auto
    review_loop.py accept <id> --loop <loop> <content-id> [--members a,b]
    review_loop.py polish <id> --loop code|batch

Records are written only here. This catches an omitted review, not a deceitful
agent: anything with a shell can forge one.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import secrets
import subprocess
import sys
import tempfile
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from enum import Enum
from pathlib import Path
from typing import Any

# Run as a script, this file's directory is on the path, not the plugin root.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from gates.critic_finding_parser import (  # noqa: E402  (must follow the sys.path insert)
    ReportError,
    ReviewReport,
    parse_review_report,
)
from gates.finding import Finding  # noqa: E402  (same)
from gates.incremental_scope import format_open_findings  # noqa: E402  (same)
from lib import gitio, settings, storage, ticket_cli, worktrees  # noqa: E402  (same)
from lib.storage.base import check_ident  # noqa: E402  (same)
from lib.storage.digest import (  # noqa: E402  (same)
    DOCUMENTS,
    approval_digest,
    normalize,
)
from lib.storage.layout import REVIEW_RECORDS, TICKETS_DIR  # noqa: E402  (same)

VERSION = 1
RECORD_FILE, BATCH_FILE = REVIEW_RECORDS
LOOPS = ("design", "code", "batch")
MUST_FIX = ("BLOCKER", "MAJOR")
EXIT_REJECTED = 4
_EVENT_TYPES = ("round", "grant", "accept", "repair", "rejected", "polish")
_AUTO_CAUSES = ("recurrence", "cap")


class ReviewError(RuntimeError):
    """A bad record, a refused request, or a failed git command."""


class RecordRejected(ReviewError):
    """`record` refused the reports; nothing but the rejection was recorded."""


class ReviewNotReady(ReviewError):
    """Enforcement: the content has not been reviewed clean or accepted."""


# ── the pure rule ──────────────────────────────────────────────────────────

class Action(str, Enum):
    COMMIT_FIRST = "commit-first"
    REVIEW = "review"
    REPAIR = "repair"
    READY = "ready"
    ESCALATE = "escalate"


@dataclass(frozen=True)
class Facts:
    """What is true of the content right now."""

    dirty: bool
    content: str
    accepted_current: bool  # the latest acceptance covers this content
    latest_current: bool  # the latest round covers this content


@dataclass(frozen=True)
class Decision:
    action: Action
    cause: str = ""


def _after_last(events: Sequence[dict], *kinds: str) -> Sequence[dict]:
    """The events after the latest one of `kinds` (all of them when none is)."""
    for index in range(len(events) - 1, -1, -1):
        if events[index]["type"] in kinds:
            return events[index + 1:]
    return events


def _trailing(rounds: Sequence[dict], key: str, value: bool) -> int:
    count = 0
    for event in reversed(rounds):
        if event[key] is not value:
            break
        count += 1
    return count


def decide(events: Sequence[dict], facts: Facts, max_rounds: int) -> Decision:
    """The next action. Counts and recurrence cover only what happened after
    the latest grant or acceptance."""
    if facts.dirty:
        return Decision(Action.COMMIT_FIRST)
    if facts.accepted_current:
        return Decision(Action.READY)
    recent = _after_last(events, "grant", "accept")
    if sum(e["type"] == "rejected" for e in _after_last(recent, "round")) >= 2:
        return Decision(Action.ESCALATE, "rejected")
    rounds = [e for e in recent if e["type"] == "round"]
    # Rounds keep running without a clean one: stop instead of asking for more.
    capped = _trailing(rounds, "clean", False) >= max_rounds
    review = Decision(Action.ESCALATE, "cap") if capped else Decision(Action.REVIEW)
    # A grant resets the counts but not the verdict: only an acceptance retires a round.
    unaccepted = [e for e in _after_last(events, "accept") if e["type"] == "round"]
    if not unaccepted:
        return review
    latest = unaccepted[-1]
    if not latest["blocking"]:
        return Decision(Action.READY) if facts.latest_current else review
    if rounds and rounds[-1]["returned"]:
        return Decision(Action.ESCALATE, "recurrence")
    if _trailing(rounds, "blocking", True) >= max_rounds:
        return Decision(Action.ESCALATE, "cap")
    if not facts.latest_current:
        return review
    repairs = sum(
        e["type"] == "repair" and e["content"] == facts.content
        for e in _after_last(recent, "round")
    )
    if repairs >= 2:
        return Decision(Action.ESCALATE, "unchanged")
    return Decision(Action.REPAIR)


def _finding_number(ident: str) -> int:
    """The 12 of `F12`."""
    return int(ident[1:])


def finding_state(events: Sequence[dict]) -> tuple[dict[str, dict], list[str], set[str]]:
    """(every recorded finding by id, the open ids, the retired ids)."""
    known: dict[str, dict] = {}
    open_ids: set[str] = set()
    retired: set[str] = set()
    for event in events:
        if event["type"] == "accept":
            retired |= open_ids
            open_ids = set()
        elif event["type"] == "round":
            open_ids -= set(event["resolved"])
            open_ids |= set(event["still"])
            for finding in event["findings"]:
                known[finding["id"]] = finding
                open_ids.add(finding["id"])
    return known, sorted(open_ids, key=_finding_number), retired


# ── content ────────────────────────────────────────────────────────────────

@dataclass(frozen=True)
class Snapshot:
    """What a round, an acceptance, or a token covers."""

    design: str
    commit: str = ""
    base: str = ""
    tree: str = ""
    members: tuple[str, ...] = ()

    @property
    def content(self) -> str:
        if not self.tree:
            return self.design
        parts = "\0".join((self.design, self.tree, *self.members))
        return hashlib.sha256(parts.encode()).hexdigest()

    def to_json(self) -> dict[str, Any]:
        return {**asdict(self), "members": list(self.members)}

    @classmethod
    def from_json(cls, data: dict) -> Snapshot:
        try:
            return cls(**{**data, "members": tuple(data.get("members", ()))})
        except TypeError as exc:
            raise ReviewError(f"unknown snapshot in the review record: {exc}") from exc


def _git(cwd: Path, *args: str, ok: tuple[int, ...] = (0,)) -> tuple[int, str]:
    proc = gitio.git(cwd, *args, check=False)
    if proc.returncode not in ok:
        raise ReviewError(f"git {' '.join(args)} failed: {proc.stderr.strip()}")
    return proc.returncode, proc.stdout


def _ticket_root(repo: Path) -> str:
    """This project's ticket root from the git top level, with a trailing slash."""
    return (worktrees.project_offset(repo) / TICKETS_DIR).as_posix() + "/"


def _diff(repo: Path, older: str, newer: str) -> str:
    """The change outside the ticket root, for a critic to read. Bytes that are
    not UTF-8 are replaced: one such file must not stop every later review."""
    proc = subprocess.run(
        ["git", "-C", str(repo), "diff", older, newer, "--",
         ":(top)", ":(top,exclude)" + _ticket_root(repo)],
        capture_output=True, check=False,
    )
    if proc.returncode != 0:
        raise ReviewError("git diff failed: " + proc.stderr.decode("utf-8", "replace").strip())
    return proc.stdout.decode("utf-8", "replace")


def _tree_hash(repo: Path, rev: str) -> str:
    """A hash of everything in `rev` outside this project's ticket root."""
    listing = _git(repo, "ls-tree", "-r", "-z", "--full-tree", rev)[1]
    excluded = _ticket_root(repo)
    kept = [
        entry for entry in listing.split("\0")
        if entry and not entry.split("\t", 1)[1].startswith(excluded)
    ]
    return hashlib.sha256("\0".join(kept).encode("utf-8", "surrogateescape")).hexdigest()


def _main_ref(repo: Path) -> str:
    code, _ = _git(repo, "rev-parse", "--verify", "--quiet", "refs/heads/main", ok=(0, 1))
    if code == 0:
        return "refs/heads/main"
    return _git(worktrees.branch_map(repo)[0].path, "rev-parse", "HEAD")[1].strip()


def _succeeds(repo: Path, *args: str) -> bool:
    return gitio.git(repo, *args, check=False).returncode == 0


def _has_commit(repo: Path, sha: str) -> bool:
    return _succeeds(repo, "cat-file", "-e", sha + "^{commit}")


def _is_current(repo: Path, loop: str, recorded: Snapshot, now: Snapshot) -> bool:
    """Whether `recorded` covers `now`: the same documents and members, and the
    same change, replayed onto a moved base if need be."""
    if (recorded.design, recorded.members) != (now.design, now.members):
        return False
    if loop == "design" or (recorded.tree, recorded.base) == (now.tree, now.base):
        return True
    if not (_has_commit(repo, recorded.commit) and _has_commit(repo, recorded.base)):
        return False
    replay = ["merge-tree", "--write-tree", "--merge-base=" + recorded.base]
    code, out = _git(repo, *replay, now.base, recorded.commit, ok=(0, 1))
    return code == 0 and _tree_hash(repo, out.splitlines()[0]) == now.tree


def _replace(target: Path, data: bytes) -> None:
    """Atomically replace `target` with `data`."""
    handle, tmp = tempfile.mkstemp(dir=target.parent, prefix=".review-")
    try:
        with os.fdopen(handle, "wb") as stream:
            stream.write(data)
        os.replace(tmp, target)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def slug_of(backend: storage.TicketStorage, repo: Path, ident: str) -> str:
    """The full `XXXX-slug` for a bare number or a slug."""
    check_ident(ident)
    if "-" in ident:
        return ident
    directory = backend.ticket_dir(repo, ident)
    if directory is None:
        raise ReviewError(f"no ticket directory for {ident!r}")
    return directory.name


# ── one loop of one ticket ─────────────────────────────────────────────────

class Loop:
    """The record, content, and persistence behind `<id> --loop <loop>`.

    `repo` is any project dir of the repository. The tip is the loop's own
    branch, never the ambient HEAD."""

    def __init__(
        self, repo: Path, ident: str, loop: str, *,
        branch: str | None = None, members: Sequence[str] | None = None,
    ) -> None:
        if loop not in LOOPS:
            raise ReviewError(f"unknown loop {loop!r}")
        self.repo, self.loop = repo, loop
        self.backend = storage.get_backend(repo)
        self.slug = slug_of(self.backend, repo, ident)
        prefix = "batch" if loop == "batch" else "ticket"
        self.branch = branch or f"{prefix}/{self.slug}"
        self.name = BATCH_FILE if loop == "batch" else RECORD_FILE
        self.checkout = worktrees.find(repo, self.branch)
        # `checkout` is the harness worktree records are written in; the dirty check
        # also has to see the branch checked out elsewhere, main checkout included.
        self.branch_checkout = next(
            (e.path for e in worktrees.branch_map(repo) if e.branch == self.branch), self.checkout
        )
        self.record_text = self._read(self.slug, self.name)
        self.data = self._load(self.record_text)
        self.state: dict[str, Any] = self.data["loops"].setdefault(
            loop, {"events": [], "pending": None}
        )
        self.members_given = tuple(members) if members else None

    def _load(self, text: str | None) -> dict[str, Any]:
        if text is None:
            return {"version": VERSION, "loops": {}}
        allowed = {"batch"} if self.name == BATCH_FILE else {"design", "code"}
        try:
            data = json.loads(text)
            well_formed = data["version"] == VERSION and set(data["loops"]) <= allowed and all(
                set(entry) == {"events", "pending"}
                and all(e["type"] in _EVENT_TYPES for e in entry["events"])
                for entry in data["loops"].values()
            )
        except (ValueError, KeyError, TypeError) as exc:
            raise ReviewError(f"unreadable {self.name} for {self.slug}: {exc}") from exc
        if not well_formed:
            raise ReviewError(f"unknown record in {self.name} for {self.slug}")
        return data

    def _read(self, slug: str, name: str) -> str | None:
        """One ticket file, from the loop's branch where files are committed.
        Only the files the loop uses are read: attachments may not be text."""
        committed = self.backend.capabilities.may_publish_documents
        if committed and not _succeeds(
            self.repo, "rev-parse", "--verify", "--quiet", "refs/heads/" + self.branch
        ):
            return self.backend.read(self.repo, slug, name)
        return self.backend.read_at(self.repo, self.branch, slug, name)

    @property
    def events(self) -> list[dict]:
        return self.state["events"]

    # content

    @property
    def recorded_members(self) -> tuple[str, ...] | None:
        for event in reversed(self.events):
            if "snapshot" in event:
                return tuple(event["snapshot"]["members"])
        pending = self.state["pending"]
        return tuple(pending["snapshot"]["members"]) if pending else None

    @property
    def members(self) -> tuple[str, ...]:
        if self.loop != "batch":
            return ()
        found = self.members_given or self.recorded_members
        if not found:
            raise ReviewError("a batch loop needs --members")
        return found

    def _covered_slugs(self) -> tuple[str, ...]:
        """The tickets whose documents the content covers, this one first."""
        return tuple(dict.fromkeys((self.slug, *self.members)))

    def _documents(self) -> dict[str, str | None]:
        """Every design document the content covers, keyed `slug/name`."""
        found: dict[str, str | None] = {}
        for slug in self._covered_slugs():
            for name in DOCUMENTS:
                found["/".join((slug, name))] = self._read(check_ident(slug), name)
        return found

    def snapshot(self) -> Snapshot:
        if self.loop == "design":
            documents = {n: self._read(self.slug, n) for n in DOCUMENTS}
            return Snapshot(design=approval_digest(documents))
        parts: list[bytes] = []
        for key, text in self._documents().items():
            body = b"" if text is None else normalize(text)
            header = "\0".join((key, str(text is not None), str(len(body)), ""))
            parts += [header.encode(), body]
        ref = "refs/heads/" + self.branch + "^{commit}"
        tip = _git(self.repo, "rev-parse", "--verify", ref)[1].strip()
        base = _git(self.repo, "merge-base", _main_ref(self.repo), tip)[1].strip()
        return Snapshot(
            hashlib.sha256(b"".join(parts)).hexdigest(), tip, base,
            _tree_hash(self.repo, tip), self.members,
        )

    def dirty(self) -> bool:
        """Uncommitted code in the branch's checkout, or, where documents are
        committed, uncommitted design documents."""
        checkout = self.branch_checkout
        if checkout is None:
            return False
        out = _git(checkout, "status", "--porcelain", "-z", "--untracked-files=all")[1]
        entries = iter(filter(None, out.split("\0")))
        paths: list[str] = []
        for entry in entries:
            # With -z, a rename or copy is followed by its other path as a bare entry.
            paths.append(entry[3:])
            if entry[0] in "RC" or entry[1] in "RC":
                paths.append(next(entries, ""))
        excluded = _ticket_root(self.repo)
        if any(path and not path.startswith(excluded) for path in paths):
            return True
        if not self.backend.capabilities.may_publish_documents:
            return False
        watched = tuple(
            "/".join((TICKETS_DIR, slug, name))
            for slug in self._covered_slugs()
            for name in DOCUMENTS
        )
        return any(path.endswith(watched) for path in paths)

    def _event_current(self, kind: str, now: Snapshot) -> bool:
        for event in reversed(self.events):
            if event["type"] == kind:
                return _is_current(self.repo, self.loop, Snapshot.from_json(event["snapshot"]), now)
        return False

    def decision(self) -> tuple[Decision, Snapshot]:
        now = self.snapshot()
        facts = Facts(
            self.dirty(), now.content,
            self._event_current("accept", now), self._event_current("round", now),
        )
        project = worktrees.main_project_dir(self.repo)
        return decide(self.events, facts, settings.load_review_max_rounds(project)), now

    # persistence

    def save(self) -> None:
        """Atomically write the record and persist it through ticket storage."""
        if self.checkout is None and self.backend.capabilities.may_publish_documents:
            raise ReviewError(f"no worktree is checked out for {self.branch!r}")
        self.backend.check_writable(self.repo)
        directory = self.backend.status_dir(self.repo, self.checkout or self.repo, self.slug)
        if not directory.is_dir():
            raise ReviewError(f"no ticket directory at {directory}")
        text = json.dumps(self.data, indent=1, sort_keys=True) + "\n"
        target = directory / self.name
        previous = target.read_bytes() if target.exists() else None
        _replace(target, text.encode("utf-8"))
        try:
            self.backend.save_record(self.repo, directory, self.slug, self.name)
        except (RuntimeError, OSError):  # every StorageError is a RuntimeError
            if previous is None:
                target.unlink()
            else:
                _replace(target, previous)
            raise
        self.record_text = text

    # verbs

    def brief(self, now: Snapshot, panels: Sequence[str]) -> tuple[dict[str, str], str]:
        """The scope and the text each critic of the next review is given."""
        last = next((e["snapshot"] for e in reversed(self.events) if "snapshot" in e), None)
        previous = None if last is None else Snapshot.from_json(last)
        scope = {"mode": "full", "base": now.base, "commit": now.commit}
        diff = None
        if (
            self.loop != "design" and previous is not None
            and (previous.design, previous.members) == (now.design, now.members)
            and _has_commit(self.repo, previous.commit)
            and _succeeds(self.repo, "merge-base", "--is-ancestor", previous.commit, now.commit)
        ):
            scope = {"mode": "since", "base": previous.commit, "commit": now.commit}
            diff = _diff(self.repo, previous.commit, now.commit)
        known, open_ids, retired = finding_state(self.events)
        resolved = [
            (i, known[i]["header"])
            for i in sorted(set(known) - set(open_ids) - retired, key=_finding_number)
        ]
        findings = [
            (i, Finding("", None, known[i]["severity"], "", "\n".join((
                "To be marked by: " + _owner(known[i], panels),
                known[i]["header"], known[i]["text"],
            )).strip()))
            for i in open_ids
        ]
        text = format_open_findings(findings, diff, resolved)
        if known and self.backend.capabilities.untrusted_documents:
            text = ticket_cli.wrap_untrusted("open-findings", text)
        return scope, text

    def next(self, panels: Sequence[str] = (), *, peek: bool = False) -> dict[str, Any]:
        decision, now = self.decision()
        result: dict[str, Any] = {
            "action": decision.action.value, "cause": decision.cause,
            "content": now.content, "open": finding_state(self.events)[1],
        }
        if peek:
            return result
        if decision.action is Action.REPAIR:
            self.events.append({"type": "repair", "content": now.content})
        elif decision.action is Action.REVIEW:
            if not panels:
                raise ReviewError("`next` needs --panels to start a review")
            token = secrets.token_hex(8)
            chosen = sorted(set(panels))
            self.state["pending"] = {
                "token": token, "panels": chosen, "snapshot": now.to_json(),
            }
            scope, brief = self.brief(now, chosen)
            result.update(
                token=token, panels=chosen, scope=scope, brief=brief,
                round=1 + sum(e["type"] == "round" for e in self.events),
            )
        else:
            return result
        self.save()
        return result

    def record(self, token: str, texts: Sequence[str]) -> dict[str, Any]:
        try:
            event, summary = self._round(token, texts)
        except (ReportError, RecordRejected) as exc:
            self._keep_rejected(texts, str(exc))
            self.events.append({"type": "rejected"})
            self.save()
            raise RecordRejected(str(exc)) from exc
        self.events.append(event)
        self.state["pending"] = None
        self.save()
        return summary

    def _round(self, token: str, texts: Sequence[str]) -> tuple[dict, dict]:
        pending = self.state["pending"]
        if not pending or pending["token"] != token:
            raise RecordRejected("unknown or already used token; run `next` again")
        # The token pins the member list, which may differ from the last round's.
        self.members_given = tuple(pending["snapshot"]["members"]) or None
        now = self.snapshot()
        if self.dirty() or now.content != Snapshot.from_json(pending["snapshot"]).content:
            raise RecordRejected("the content changed since `next`; review it again")
        reports = [parse_review_report(text) for text in texts]
        panels = sorted(p for report in reports for p in report.panels)
        if panels != pending["panels"]:
            raise RecordRejected(
                f"the reports cover {panels}, the review is for {pending['panels']}"
            )
        known, open_ids, retired = finding_state(self.events)
        still, resolved, returned = _marks(reports, panels, known, open_ids, retired)

        number = max(map(_finding_number, known), default=0)
        findings: list[dict] = []
        minors = 0
        for report in reports:
            for found in report.findings:
                minors += found.severity == "MINOR"
                if found.severity not in MUST_FIX:
                    continue
                for ident in found.recurs:
                    if ident not in known:
                        raise RecordRejected(f"unknown finding id {ident}")
                    if ident in retired:
                        continue
                    if ident in open_ids:
                        still.add(ident)
                    else:
                        returned.add(ident)
                number += 1
                findings.append({
                    "id": f"F{number}", "severity": found.severity,
                    "panel": _panel_of(found.label, report.panels),
                    "header": found.header, "text": found.text,
                })
        still |= returned
        resolved -= still
        blocking = bool(findings or still)
        event = {
            "type": "round", "snapshot": now.to_json(), "panels": panels,
            "findings": findings, "still": sorted(still), "resolved": sorted(resolved),
            "returned": sorted(returned), "blocking": blocking,
            "clean": not blocking and not minors,
        }
        summary = {
            "blocking": blocking, "fixed": sorted(resolved), "persisted": sorted(still - returned),
            "new": [f["id"] for f in findings], "returned": sorted(returned),
        }
        return event, summary

    def _keep_rejected(self, texts: Sequence[str], reason: str) -> None:
        root = worktrees.main_project_dir(self.repo) / ".harness" / "review"
        target = root / "-".join((self.slug, self.loop, secrets.token_hex(4)))
        target.mkdir(parents=True, exist_ok=True)
        (root / ".gitignore").write_text("*\n", encoding="utf-8")
        (target / "reason.txt").write_text(reason + "\n", encoding="utf-8")
        for index, text in enumerate(texts, 1):
            (target / f"report-{index}.md").write_text(text, encoding="utf-8")

    def grant(self, by: str) -> None:
        if by == "auto":
            if self.loop == "design":
                raise ReviewError("the design loop takes no automatic grant")
            if any(e["type"] == "grant" and e["by"] == "auto" for e in self.events):
                raise ReviewError("this loop already used its one automatic grant")
            decision = self.decision()[0]
            if decision.action is not Action.ESCALATE or decision.cause not in _AUTO_CAUSES:
                raise ReviewError("an automatic grant answers only a recurrence or a cap")
        self.events.append({"type": "grant", "by": by})
        self.save()

    def accept(self, content: str) -> None:
        now = self.snapshot()
        if self.dirty():
            raise ReviewError("uncommitted changes: commit before accepting")
        if content != now.content:
            raise ReviewError(f"stale content id; the current content is {now.content}")
        self.events.append({"type": "accept", "snapshot": now.to_json()})
        self.state["pending"] = None
        self.save()

    def polish(self) -> None:
        if self.loop == "design":
            raise ReviewError("craft polish belongs to the code and batch loops")
        if any(e["type"] == "polish" for e in self.events):
            raise ReviewError("craft polish already ran once for this loop")
        self.events.append({"type": "polish"})
        self.save()


def _panel_of(label: str, panels: Sequence[str]) -> str:
    """The report panel a finding's label starts with, else the report's first."""
    for panel in sorted(panels, key=len, reverse=True):
        if label == panel or label.startswith((panel + " /", panel + " ·")):
            return panel
    return panels[0]


def _owner(finding: dict, panels: Sequence[str]) -> str:
    """The panel whose report must mark `finding`: its own, else Core."""
    return finding["panel"] if finding["panel"] in panels else "Core"


def _marks(
    reports: Sequence[ReviewReport], panels: Sequence[str], known: dict[str, dict],
    open_ids: Sequence[str], retired: set[str],
) -> tuple[set[str], set[str], set[str]]:
    """(still present, resolved, returned) ids. Every open one must be marked
    by the report that covers its panel."""
    for report in reports:
        unknown = sorted({*report.still, *report.resolved} - set(known))
        if unknown:
            raise RecordRejected(f"unknown finding id(s): {', '.join(unknown)}")
    for ident in open_ids:
        owner = _owner(known[ident], panels)
        owners = [r for r in reports if owner in r.panels] or list(reports)
        if not any(ident in (*r.still, *r.resolved) for r in owners):
            raise RecordRejected(f"{ident} is open and the {owner} report does not mark it")
    marked_still = {i for r in reports for i in r.still} - retired
    still = marked_still & set(open_ids)
    resolved = {i for r in reports for i in r.resolved} & set(open_ids)
    # Still present although not open: it was resolved earlier and came back.
    return still, resolved - still, marked_still - set(open_ids)


# ── enforcement ────────────────────────────────────────────────────────────

def require_ready(
    repo: Path, loop: str, slug: str, branch: str | None = None,
    members: Sequence[str] | None = None,
) -> None:
    """Raise unless `loop` is `ready` for what `branch` holds and the record
    saying so is persisted. Changes nothing."""
    target = Loop(repo, slug, loop, branch=branch, members=members)
    how = (
        f"review it (`review_loop.py next {target.slug} --loop {loop}`) or have the lead "
        f"accept it (`review_loop.py accept {target.slug} --loop {loop} <content-id>`)"
    )
    if target.record_text is None or not target.events:
        now = target.snapshot()
        raise ReviewNotReady(
            f"{target.slug}: no {loop} review is recorded for content {now.content}; {how}"
        )
    reviewed = list(target.recorded_members or ())
    if members is not None and reviewed != list(members):
        raise ReviewNotReady(f"the batch members {list(members)} are not the reviewed {reviewed}")
    decision, now = target.decision()
    if decision.action is not Action.READY:
        cause = f" ({decision.cause})" if decision.cause else ""
        raise ReviewNotReady(
            f"{target.slug}: the {loop} loop says {decision.action.value}{cause} for "
            f"content {now.content}; {how}"
        )
    if target.backend.unsaved_record(repo, target.branch, target.slug, target.name):
        raise ReviewNotReady(f"{target.slug}: {target.name} is not persisted")


# ── CLI ────────────────────────────────────────────────────────────────────

def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="review_loop.py")
    verbs = parser.add_subparsers(dest="verb", required=True)
    for verb in ("next", "record", "grant", "accept", "polish"):
        sub = verbs.add_parser(verb)
        sub.add_argument("id")
        sub.add_argument("--loop", required=True, choices=LOOPS)
        if verb == "next":
            sub.add_argument("--panels", default="")
            sub.add_argument("--peek", action="store_true")
        if verb in ("next", "accept"):
            sub.add_argument("--members", default="")
        if verb == "record":
            sub.add_argument("token")
            sub.add_argument("reports", nargs="+")
        if verb == "grant":
            sub.add_argument("--by", required=True, choices=("lead", "auto"))
        if verb == "accept":
            sub.add_argument("content")
    return parser


def _split(value: str) -> list[str]:
    return [part.strip() for part in value.split(",") if part.strip()]


def _run(repo: Path, args: argparse.Namespace) -> dict[str, Any]:
    target = Loop(repo, args.id, args.loop, members=_split(getattr(args, "members", "")))
    if args.verb == "next":
        return target.next(_split(args.panels), peek=args.peek)
    if args.verb == "record":
        texts = [Path(p).read_text(encoding="utf-8") for p in args.reports]
        return target.record(args.token, texts)
    if args.verb == "grant":
        target.grant(args.by)
    elif args.verb == "accept":
        target.accept(args.content)
    else:
        target.polish()
    return {"ok": True}


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    from lib.ticket import find_tickets_root  # lib.ticket imports this module

    try:
        print(json.dumps(_run(find_tickets_root(Path.cwd()).parent, args), indent=1))
    except RecordRejected as exc:
        print(f"record rejected: {exc}", file=sys.stderr)
        return EXIT_REJECTED
    except (storage.StorageError, OSError, RuntimeError, ValueError) as exc:
        print(f"{args.verb}: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
