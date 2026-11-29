"""How a ticket document is laid out across an issue (ticket 0090).

Each issue body or comment that holds ticket text starts with one hidden marker
line; everything after that line is content. Content is stored with LF endings,
and compared in the same normalized form the approval digest uses."""
from __future__ import annotations

import hashlib
import re
from dataclasses import astuple, dataclass

from lib.storage.base import StorageError
from lib.storage.digest import normalize

#: Characters per chunk. The real limit was probed at 262,144 bytes, so even
#: 60,000 four-byte characters fit, and the marker line has room.
CHUNK = 60_000
_MARKER = re.compile(
    r"<!-- harness:v1 repo=(\S+) ticket=(\S+) doc=(\S+) chunk=(\d+)/(\d+) "
    r"epoch=(\S+) digest=(\S+) key=(\S+) -->\r?"
)


@dataclass(frozen=True)
class Marker:
    repo: str
    ticket: str
    doc: str  # "-" before the ticket has any document
    index: int
    total: int
    epoch: str
    digest: str  # of the whole document
    key: str = "-"  # the control record's own, so no other project's issue matches


def body(marker: Marker, content: str) -> str:
    repo, ticket, doc, index, total, epoch, digest, key = astuple(marker)
    header = (
        f"<!-- harness:v1 repo={repo} ticket={ticket} doc={doc} chunk={index}/{total} "
        f"epoch={epoch} digest={digest} key={key} -->"
    )
    return f"{header}\n{content}"


def parse(text: str) -> tuple[Marker, str] | None:
    """(marker, normalized content), or None when `text` is not a chunk."""
    header, _, content = text.partition("\n")
    found = _MARKER.fullmatch(header)
    if found is None:
        return None
    repo, ticket, doc, index, total, epoch, digest, key = found.groups()
    marker = Marker(repo, ticket, doc, int(index), int(total), epoch, digest, key)
    return marker, newlines(content)


def content(text: str) -> str:
    """The content of a body already known to be a chunk."""
    parsed = parse(text)
    if parsed is None:
        raise StorageError("expected a chunk, found text without a marker line")
    return parsed[1]


def newlines(text: str) -> str:
    return text.replace("\r\n", "\n").replace("\r", "\n")


def split(text: str) -> list[str]:
    text = newlines(text)
    return [text[i:i + CHUNK] for i in range(0, len(text), CHUNK)] or [""]


def digest(text: str) -> str:
    return hashlib.sha256(normalize(text)).hexdigest()


def decode(name: str, data: bytes) -> str:
    """`data` as text the API will store unaltered."""
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise StorageError(f"{name} is not UTF-8; GitHub storage cannot hold it") from exc
    if "\x00" in text:
        raise StorageError(f"{name} contains a NUL character, which GitHub would alter")
    return text
