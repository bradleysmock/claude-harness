"""What of an issue is believed (ticket 0090).

Content that matches the manifest digest is trusted, whoever wrote it. Anything
else is a problem that blocks, and `adopt` is the only way out: it shows the new
text with its authors and records exactly the digest that was shown. Comments by
people without write access are ignored."""
from __future__ import annotations

import hashlib
from dataclasses import dataclass

from lib.storage import codec
from lib.storage.base import StorageError
from lib.storage.gh import Gh, Issue, Item

PROBLEM = "problem.md"  # its first chunk is the issue body
#: The issue body until problem.md is first published.
PLACEHOLDER = "_Design pending._\n"
BODY_EDITED = (
    "the issue body was edited before problem.md was first published: "
    "review it with `ticket adopt`"
)


def _items(issue: Issue) -> dict[int, Item]:
    return {item.id: item for item in (issue.body, *issue.comments)}


def listed_ids(record: dict) -> set[int]:
    """Every comment id the record accounts for."""
    pending = (record.get("pending") or {}).get("docs", {})
    entries = [*record["docs"].values(), *pending.values()]
    return {i for e in entries for i in e["chunks"] if i} | set(record["obsolete"])


def unlisted(client: Gh, record: dict, issue: Issue, slug: str) -> list[tuple[codec.Marker, Item]]:
    """Writer-authored chunk comments of this ticket that the record does not name."""
    known = listed_ids(record)
    found = []
    for item in issue.comments:
        parsed = codec.parse(item.body)
        if parsed is None or item.id in known:
            continue
        marker = parsed[0]
        if (marker.repo, marker.ticket) == (client.repo, slug) and client.is_writer(item.author):
            found.append((marker, item))
    return found


def body_edit(record: dict, issue: Issue) -> str | None:
    """Text someone put in the body of an issue that has no problem.md yet, which
    a first publish would overwrite. None when the body holds nothing to lose."""
    if PROBLEM in record["docs"]:
        return None
    parsed = codec.parse(issue.body.body)
    if parsed is None:
        text = codec.newlines(issue.body.body)
    else:
        marker, text = parsed
        if marker.doc == "-" and text.strip() == PLACEHOLDER.strip():
            return None
        pending = (record.get("pending") or {}).get("docs", {}).get(PROBLEM)
        if pending and marker.doc == PROBLEM and codec.digest(text) == pending["parts"][0]:
            return None  # our own unfinished publish
    return text if text.strip() else None


def chunk_problem(
    items: dict[int, Item], repo: str, slug: str, name: str, entry: dict, position: int,
    also: str | None = None,
) -> str:
    """Why chunk `position` (from 0) of `name` is not what the manifest says."""
    identifier = entry["chunks"][position]
    label = f"{name} chunk {position + 1}/{len(entry['chunks'])}"
    item = items.get(identifier)
    if item is None:
        return f"{label} is missing from the issue"
    parsed = codec.parse(item.body)
    if parsed is None:
        return f"{label} has lost its marker line"
    marker, content = parsed
    if (marker.repo, marker.ticket, marker.doc) != (repo, slug, name):
        return f"{label} is marked as something else"
    if codec.digest(content) not in (entry["parts"][position], also):
        return f"{label} differs from the manifest (`ticket adopt` to review it)"
    return ""


def assemble(client: Gh, record: dict, issue: Issue, slug: str) -> tuple[dict[str, str], list[str]]:
    """(document texts, problems). Texts are only meaningful with no problems."""
    items = _items(issue)
    texts: dict[str, str] = {}
    problems: list[str] = []
    for name, entry in sorted(record["docs"].items()):
        found = [
            p for position in range(len(entry["chunks"]))
            if (p := chunk_problem(items, client.repo, slug, name, entry, position))
        ]
        problems += found
        if found:
            continue
        text = "".join(codec.content(items[i].body) for i in entry["chunks"])
        if codec.digest(text) != entry["digest"]:
            problems.append(f"{name} differs from the manifest")
        texts[name] = text
    problems += [
        f"unlisted chunk of {marker.doc} in comment {item.id}: remove it on GitHub, "
        "or review it with `ticket adopt`"
        for marker, item in unlisted(client, record, issue, slug)
    ]
    if body_edit(record, issue) is not None:
        problems.append(BODY_EDITED)
    return texts, problems


# ── adopt ─────────────────────────────────────────────────────────────────

@dataclass(frozen=True)
class Preview:
    text: str  # what the lead reads
    token: str  # names exactly that content
    entries: dict[str, dict]  # manifest entries `--confirm` records
    texts: dict[str, str]
    docs: dict  # the manifest and pending publish this was drawn from
    pending: dict | None
    strays: frozenset[int]  # comments of that pending publish, recorded or not
    typed: str | None  # body text that confirming records as problem.md


def _who(item: Item) -> str:
    edited = f", last edited by {item.editor}" if item.editor else ""
    return f"written by {item.author or 'an account that no longer exists'}{edited}"


def _candidates(
    client: Gh, record: dict, issue: Issue, slug: str
) -> dict[str, list[tuple[codec.Marker, Item]]]:
    """Per document, the manifest-listed chunks still present plus writer-authored
    unlisted ones. Leftovers of an unfinished publish are not candidates."""
    items = _items(issue)
    pending = (record.get("pending") or {}).get("docs", {})
    found: dict[str, list[tuple[codec.Marker, Item]]] = {}
    for name, entry in record["docs"].items():
        for position, identifier in enumerate(entry["chunks"]):
            item = items.get(identifier)
            if item is None:
                continue
            parsed = codec.parse(item.body)
            if parsed is None:
                raise StorageError(f"{name} chunk {position + 1} has lost its marker line; restore it")
            found.setdefault(name, []).append((parsed[0], item))
    for marker, item in unlisted(client, record, issue, slug):
        if marker.digest != pending.get(marker.doc, {}).get("digest"):
            found.setdefault(marker.doc, []).append((marker, item))
    return found


def preview(client: Gh, record: dict, issue: Issue, slug: str, documents: tuple[str, ...]) -> Preview:
    candidates = _candidates(client, record, issue, slug)
    lines: list[str] = []
    entries: dict[str, dict] = {}
    texts: dict[str, str] = {}
    for name in sorted(set(record["docs"]) | set(candidates)):
        if name not in documents:
            raise StorageError(f"unknown document {name!r} in the issue")
        found = candidates.get(name, [])
        entry = record["docs"].get(name)
        if entry is None or {i.id for _, i in found} - set(entry["chunks"]):
            ordered = sorted(found, key=lambda pair: pair[0].index)
            if [m.index for m, _ in ordered] != list(range(1, len(ordered) + 1)):
                raise StorageError(f"{name} has missing or duplicate chunks; fix them on GitHub")
        else:
            by_id = {i.id: (m, i) for m, i in found}
            if set(by_id) != set(entry["chunks"]):
                raise StorageError(f"{name} has a missing chunk; restore it on GitHub")
            ordered = [by_id[i] for i in entry["chunks"]]
        parts = [codec.content(item.body) for _, item in ordered]
        text = "".join(parts)
        new = {
            "digest": codec.digest(text),
            "parts": [codec.digest(p) for p in parts],
            "chunks": [item.id for _, item in ordered],
        }
        if entry is not None and (new["digest"], new["chunks"]) == (entry["digest"], entry["chunks"]):
            continue
        entries[name], texts[name] = new, text
        lines.append(f"===== {name} =====")
        lines += [f"chunk {n}: {_who(item)}" for n, (_, item) in enumerate(ordered, 1)]
        lines.append(text)
    typed = body_edit(record, issue)
    if typed is not None:
        if len(typed) > codec.CHUNK:
            raise StorageError("the issue body is too long to adopt; move its text into problem.md")
        digest = codec.digest(typed)
        entries[PROBLEM] = {"digest": digest, "parts": [digest], "chunks": [0]}
        texts[PROBLEM] = typed
        lines += [f"===== {PROBLEM} (the issue body) =====", f"chunk 1: {_who(issue.body)}", typed]
    pending = record.get("pending")
    if not entries and not pending:
        raise StorageError("nothing to adopt: the issue matches the manifest")
    if pending:
        note = "confirming also discards the unfinished publish of " + pending["owner"]
        lines = [note, *lines]
    stamp = repr((sorted((n, e["digest"], e["chunks"]) for n, e in entries.items()),
                  (pending or {}).get("owner")))
    token = hashlib.sha256(stamp.encode("utf-8")).hexdigest()[:16]
    dropped = (pending or {}).get("docs", {})
    strays = frozenset(
        item.id for marker, item in unlisted(client, record, issue, slug)
        if marker.digest == dropped.get(marker.doc, {}).get("digest")
    )
    return Preview(
        "\n".join(lines), token, entries, texts, record["docs"], record.get("pending"), strays,
        typed,
    )
