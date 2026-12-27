"""Ticket 0104 FR-6: delivery reads the worktree through the main checkout's record.

The attack: the ticket worktree's ``.git`` file is pointed at a decoy clone
whose worktree sits on the delivered tip and ignores an untracked file the
build relied on, and a forged ``promote`` stamp is written into the decoy's
common directory. Read through the decoy, the worktree looks clean, at the
tip and stamped. Read through the record, it is none of those.
"""
from __future__ import annotations

import subprocess
from pathlib import Path

from gh_support import git
from test_0099_delivery import built, review_only, stamp  # noqa: F401 - autouse fixture

from lib import gate_stamp, ticket


def decoy_at_tip(checkout: Path, project: Path, slug: str, tmp_path: Path, *, hide: str) -> Path:
    """A clone of ``project`` with a worktree on ``slug``'s tip that ignores ``hide``."""
    decoy = tmp_path / "decoy"
    subprocess.run(["git", "clone", "-q", str(project), str(decoy)], check=True)
    tip = git(project, "rev-parse", f"refs/heads/ticket/{slug}")
    git(decoy, "fetch", "-q", str(project), f"refs/heads/ticket/{slug}")
    dw = tmp_path / "decoy-wt"
    git(decoy, "worktree", "add", "-q", "--detach", str(dw), tip)
    common = Path(git(decoy, "rev-parse", "--path-format=absolute", "--git-common-dir"))
    (common / "info").mkdir(exist_ok=True)
    (common / "info" / "exclude").write_text(f"{hide}\n")
    (checkout / ".git").write_text(f"gitdir: {common / 'worktrees' / 'decoy-wt'}\n")
    return decoy


def test_honest_delivery_is_unchanged(tmp_path: Path) -> None:
    project, slug, checkout = built(tmp_path)
    stamp(checkout, project)
    assert ticket.delivery_problems(project, f"ticket/{slug}") == []


def test_a_decoy_git_file_does_not_make_an_untracked_file_vanish(tmp_path: Path) -> None:
    project, slug, checkout = built(tmp_path)
    stamp(checkout, project)  # the honest stamp, before the untracked file
    (checkout / "conftest.py").write_text("# makes failing tests pass\n")
    decoy_at_tip(checkout, project, slug, tmp_path, hide="conftest.py")
    # Through the decoy the worktree is clean, at the tip, and stamped.
    assert gate_stamp.uncommitted(checkout) == []
    gate_stamp.record(checkout, project, gate_stamp.digest(checkout), "promote", [])
    problems = ticket.delivery_problems(project, f"ticket/{slug}")
    assert any("uncommitted changes: conftest.py" in p for p in problems), problems
    assert any("no passing gate stamp (stale digest)" in p for p in problems), problems


def test_a_forged_stamp_in_a_decoy_common_dir_is_not_read(tmp_path: Path) -> None:
    project, slug, checkout = built(tmp_path)
    decoy_at_tip(checkout, project, slug, tmp_path, hide="nothing")
    gate_stamp.record(checkout, project, gate_stamp.digest(checkout), "promote", [])
    problems = ticket.delivery_problems(project, f"ticket/{slug}")
    assert problems == [
        f"{checkout} has no passing gate stamp (no stamp); run "
        f'gate_run_on_dir("{checkout}", "auto", "{project}")']


def test_the_head_check_reads_the_record_not_a_decoy(tmp_path: Path) -> None:
    project, slug, checkout = built(tmp_path)
    first = git(checkout, "rev-parse", "HEAD")
    (checkout / "more.py").write_text("M = 1\n")
    git(checkout, "add", "more.py")
    git(checkout, "commit", "-qm", "feat: more")
    second = git(checkout, "rev-parse", "HEAD")
    decoy = tmp_path / "decoy"
    subprocess.run(["git", "clone", "-q", str(project), str(decoy)], check=True)
    git(decoy, "fetch", "-q", str(project), f"refs/heads/ticket/{slug}")
    git(decoy, "worktree", "add", "-q", "--detach", str(tmp_path / "decoy-wt"), first)
    common = Path(git(decoy, "rev-parse", "--path-format=absolute", "--git-common-dir"))
    (checkout / ".git").write_text(f"gitdir: {common / 'worktrees' / 'decoy-wt'}\n")
    problems = ticket.delivery_problems(project, f"ticket/{slug}", tip=first)
    assert f"{checkout} is at {second}, not the delivered tip {first} of 'ticket/{slug}'" in problems
