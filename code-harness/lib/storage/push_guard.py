"""No ticket file leaves the machine in `local` mode (ticket 0089).

Before every harness push, each commit in the pushed range is checked for ticket
paths, flat or nested. Any git failure blocks. The one exemption is a migration
commit whose only ticket changes are removals."""
from __future__ import annotations

import re
from pathlib import Path

from lib import gitio

MIGRATION_TRAILER = "Ticket-Storage-Migration:"
#: A per-ticket path in a project tree, or a ticket archive on the ledger branch.
_TICKET_PATH = re.compile(
    r"(?:^|/)\.tickets/(?:local/|github/|completed/|\d{4}-)|^(?:cancelled|abandoned)/\d{4}-"
)
_OPTIONS_WITHOUT_VALUE = ("-u", "--set-upstream", "--force", "-f")


class _Delete(Exception):
    pass


def _sources(repo: Path, args: tuple[str, ...]) -> list[str]:
    """The revisions `git push <args>` would send."""
    if "--delete" in args or "-d" in args:
        raise _Delete
    positional = []
    for arg in args:
        if arg.startswith("--force-with-lease") or arg in _OPTIONS_WITHOUT_VALUE:
            continue
        if arg.startswith("-"):
            raise gitio.PushVetoed(f"cannot tell what `git push {arg}` would send")
        positional.append(arg)
    refspecs = positional[1:] or ["HEAD"]
    return [spec.lstrip("+").split(":", 1)[0] for spec in refspecs if not spec.startswith(":")]


def _out(repo: Path, *args: str) -> str:
    proc = gitio.git(repo, *args, check=False)
    if proc.returncode != 0:
        raise gitio.PushVetoed(f"cannot inspect the push: {proc.stderr.strip()}")
    return proc.stdout


def check(repo: Path, args: tuple[str, ...]) -> None:
    try:
        sources = _sources(repo, args)
    except _Delete:
        return
    for source in sources:
        commits = _out(repo, "rev-list", source, "--not", "--remotes").split()
        for commit in commits:
            changes = _out(
                repo, "diff-tree", "-r", "-m", "--root", "--no-renames", "--no-commit-id",
                "--name-status", "-z", commit,
            ).split("\0")
            hits = [
                (status, path)
                for status, path in zip(changes[::2], changes[1::2])
                if _TICKET_PATH.search(path)
            ]
            if not hits:
                continue
            message = _out(repo, "show", "-s", "--format=%B", commit)
            if MIGRATION_TRAILER in message and all(status == "D" for status, _ in hits):
                continue
            raise gitio.PushVetoed(
                f"push blocked: commit {commit[:12]} carries ticket path {hits[0][1]!r} "
                "and ticket files stay out of git here"
            )
