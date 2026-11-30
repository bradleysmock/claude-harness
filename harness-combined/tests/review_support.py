"""Record review rounds through the helper, as a flow would (ticket 0091)."""
from __future__ import annotations

import contextlib
from collections.abc import Iterator, Sequence
from pathlib import Path

from lib import gitio, review_loop, worktrees


def report(*lines: str, panels: str = "Core", blocker: int = 0, major: int = 0, minor: int = 0) -> str:
    body = "\n".join(lines) or "No findings."
    counts = f"Findings: BLOCKER={blocker} MAJOR={major} MINOR={minor} OBS=0"
    return f"Panels active: {panels}\n\n{body}\n\n{counts}\n"


def blocker(title: str = "broken", *extra: str) -> str:
    return "\n".join(("**BLOCKER** · Core / Dimension 1 · `a.py:1`", *extra, title))


@contextlib.contextmanager
def checkout(repo: Path, branch: str) -> Iterator[Path]:
    """The worktree of `branch`, added for the duration when there is none."""
    found = worktrees.find(repo, branch)
    if found is not None:
        yield found
        return
    path = repo / ".worktrees" / worktrees.dir_name(branch)
    gitio.git(repo, "worktree", "prune")
    gitio.git(repo, "worktree", "add", "--quiet", str(path), branch)
    try:
        yield path
    finally:
        gitio.git(repo, "worktree", "remove", "--force", str(path))


def clean_round(
    repo: Path, slug: str, loop: str = "code", *,
    branch: str | None = None, members: Sequence[str] | None = None,
) -> None:
    """Review `slug` clean when the loop asks for a review; otherwise leave it."""
    name = branch or f"{'batch' if loop == 'batch' else 'ticket'}/{slug}"
    with checkout(repo, name):
        target = review_loop.Loop(repo, slug, loop, branch=name, members=members)
        step = target.next(["Core"])
        if step["action"] == "review":
            target.record(step["token"], [report()])
