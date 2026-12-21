"""Release a Stop-hook block that repeats unchanged (ticket 0099, FR-8).

A Stop hook that blocks with exit 2 makes the session continue; if nothing the
session can do changes the block, it would block forever. Each hook therefore
remembers the sha256 of the last block message it reported for a session: the
same message again is released (the hook prints it as a notice and exits 0);
any other message blocks and is remembered; a run that does not block forgets.
So only back-to-back identical blocks are released, and any edit that changes
what blocks (block messages carry digests, never times) blocks again.

A release only lets the turn end: delivery checks gate stamps itself.

Files live under ``<git common dir>/harness/stop-hooks/``, named by the sha256
of the hook name and the session id (so a hostile id cannot leave the store),
and are pruned after 7 days. Stdlib only.
"""
from __future__ import annotations

import hashlib
import os
import tempfile
import time
from pathlib import Path

_STORE = Path("harness") / "stop-hooks"
#: Seconds after which a remembered block is pruned.
MAX_AGE = 7 * 86400


def _path(hook: str, session_id: str, common_dir: Path) -> Path:
    name = hashlib.sha256(f"{hook}\0{session_id}".encode()).hexdigest()
    return Path(common_dir) / _STORE / name


def _prune(store: Path) -> None:
    cutoff = time.time() - MAX_AGE
    for entry in store.iterdir():
        try:
            if entry.stat().st_mtime < cutoff:
                entry.unlink()
        except OSError:
            continue


def should_block(
    hook: str, session_id: str | None, message: str, common_dir: Path | None,
) -> bool:
    """True to block with ``message``; False when it repeats the last block exactly.

    Without a session id or a store, every block blocks."""
    if not session_id or common_dir is None:
        return True
    path = _path(hook, session_id, common_dir)
    current = hashlib.sha256(message.encode()).hexdigest()
    try:
        if path.read_text(encoding="utf-8").strip() == current:
            return False
    except OSError:
        pass
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        _prune(path.parent)
        fd, tmp = tempfile.mkstemp(prefix=".release-", dir=path.parent)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(current)
            os.replace(tmp, path)
        except BaseException:
            Path(tmp).unlink(missing_ok=True)
            raise
    except OSError:
        pass  # an unwritable store only means the next repeat blocks too
    return True


def clear(hook: str, session_id: str | None, common_dir: Path | None) -> None:
    """Forget the remembered block: this run did not block."""
    if not session_id or common_dir is None:
        return
    try:
        _path(hook, session_id, common_dir).unlink(missing_ok=True)
    except OSError:
        pass
