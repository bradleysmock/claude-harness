"""The canonical approval digest (ticket 0088).

One function, so an approval recorded on one machine verifies on another: fixed
document order, UTF-8 bytes, a leading byte-order mark dropped, and every line
ending normalized to LF. Each part is length-prefixed so content cannot shift
between documents without changing the digest.
"""
from __future__ import annotations

import hashlib
from collections.abc import Mapping

DOCUMENTS = ("problem.md", "requirements.md", "solution.md")


def normalize(text: str) -> bytes:
    return text.removeprefix("﻿").replace("\r\n", "\n").replace("\r", "\n").encode("utf-8")


def approval_digest(documents: Mapping[str, str | None]) -> str:
    """Hex SHA-256 over problem, requirements, and solution. A missing document
    raises: there is nothing to approve."""
    digest = hashlib.sha256()
    for name in DOCUMENTS:
        text = documents.get(name)
        if text is None:
            raise ValueError(f"cannot digest an approval without {name}")
        body = normalize(text)
        digest.update(f"{name}\0{len(body)}\0".encode("ascii"))
        digest.update(body)
    return digest.hexdigest()
