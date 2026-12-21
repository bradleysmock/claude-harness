"""Ticket 0099 FR-10 — delivery refuses what no passing gate stamp vouches for."""
from __future__ import annotations

import subprocess
from pathlib import Path

import pytest
from gh_support import claim, git, make_repo
from review_support import clean_round

from lib import gate_stamp, review_loop, ticket, ticket_cli, worktrees


@pytest.fixture(autouse=True)
def review_only(monkeypatch: pytest.MonkeyPatch) -> None:
    """Review for real before delivery, but leave the gate check alone."""
    enforce = review_loop.require_ready

    def review_first(repo, loop, slug, branch=None, members=None):
        clean_round(repo, slug, loop, branch=branch, members=members)
        enforce(repo, loop, slug, branch, members)

    monkeypatch.setattr(review_loop, "require_ready", review_first)


def built(tmp_path: Path) -> tuple[Path, str, Path]:
    """A committed-mode ticket with one committed code change in its worktree."""
    project = make_repo(tmp_path / "repo")
    slug, _ = claim(project)
    checkout = worktrees.find(project, f"ticket/{slug}")
    assert checkout is not None
    (checkout / "feature.py").write_text("F = 1\n")
    git(checkout, "add", "feature.py")
    git(checkout, "commit", "-qm", "feat: feature")
    return project, slug, checkout


def stamp(checkout: Path, project: Path, outcome: str = "promote") -> None:
    gate_stamp.record(checkout, project, gate_stamp.digest(checkout), outcome, [])


def deliver(project: Path, slug: str) -> dict[str, str]:
    return ticket.deliver_commit(project, f"ticket/{slug}", slug, "Widget")


def _head(repo: Path) -> str:
    return git(repo, "rev-parse", "HEAD")


def test_no_stamp_or_a_block_stamp_is_refused_before_anything_merges(tmp_path: Path) -> None:
    project, slug, checkout = built(tmp_path)
    before = _head(project)
    with pytest.raises(RuntimeError, match="no passing gate stamp \\(no stamp\\)"):
        deliver(project, slug)
    stamp(checkout, project, "block")
    with pytest.raises(RuntimeError, match="stamped outcome block"):
        deliver(project, slug)
    assert _head(project) == before
    assert git(project, "status", "--porcelain") == ""


def test_a_stamped_clean_tip_delivers(tmp_path: Path) -> None:
    project, slug, checkout = built(tmp_path)
    stamp(checkout, project)
    result = deliver(project, slug)
    assert result["subject"].startswith(f"feat: {slug}")


def test_uncommitted_and_untracked_files_are_refused(tmp_path: Path) -> None:
    project, slug, checkout = built(tmp_path)
    branch = f"ticket/{slug}"
    (checkout / "feature.py").write_text("F = 2\n")
    stamp(checkout, project)
    assert ticket.delivery_problems(project, branch) == [
        f"{checkout} has uncommitted changes: feature.py"]
    git(checkout, "checkout", "--", "feature.py")
    (checkout / "scratch.py").write_text("S = 1\n")
    stamp(checkout, project)
    assert ticket.delivery_problems(project, branch) == [
        f"{checkout} has uncommitted changes: scratch.py"]
    (checkout / "scratch.py").unlink()
    stamp(checkout, project)
    (checkout / ".tickets" / slug / "status.md").write_text("status: review-ready\n")
    assert ticket.delivery_problems(project, branch) == []


def test_a_head_that_is_not_the_tip_is_refused(tmp_path: Path) -> None:
    project, slug, checkout = built(tmp_path)
    git(checkout, "checkout", "-q", "--detach", "HEAD~1")
    stamp(checkout, project)
    (problem,) = ticket.delivery_problems(project, f"ticket/{slug}")
    assert "not the delivered tip" in problem


def test_a_rebase_after_preflight_needs_a_new_gate_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys,
) -> None:
    project, slug, checkout = built(tmp_path)
    stamp(checkout, project)
    monkeypatch.chdir(project)
    assert ticket._main(["preflight", "deliver", slug[:4]]) == 0
    assert capsys.readouterr().out == "ok\n"
    (project / "upstream.py").write_text("U = 1\n")
    git(project, "add", "upstream.py")
    git(project, "commit", "-qm", "upstream")
    git(checkout, "rebase", "-q", "main")
    assert ticket._main(["preflight", "deliver", slug[:4]]) == ticket_cli.EXIT_BLOCKED
    assert "stale digest" in capsys.readouterr().err
    with pytest.raises(RuntimeError, match="stale digest"):
        deliver(project, slug)
    stamp(checkout, project)
    deliver(project, slug)


def test_a_branch_without_a_worktree_is_refused(tmp_path: Path) -> None:
    project, slug, checkout = built(tmp_path)
    git(project, "worktree", "remove", "--force", str(checkout))
    with pytest.raises(RuntimeError, match="no worktree holds"):
        deliver(project, slug)


def test_a_batch_is_refused_without_a_stamp_on_its_worktree(tmp_path: Path) -> None:
    project = make_repo(tmp_path / "repo")
    slug, _ = claim(project)
    batch = worktrees.create(project, f"batch/{slug}", f"ticket/{slug}")
    (batch / "feature.py").write_text("F = 1\n")
    git(batch, "add", "feature.py")
    git(batch, "commit", "-qm", "feat: feature")
    members = [{"slug": slug, "title": "Widget", "head": _head(batch)}]
    before = _head(project)
    with pytest.raises(RuntimeError, match="deliver_squash_batch: refusing to deliver: .*no stamp"):
        ticket.deliver_squash_batch(project, f"batch/{slug}", members)
    assert _head(project) == before
    stamp(batch, project)
    assert ticket.delivery_problems(project, f"batch/{slug}") == []


def test_the_cli_reports_the_refusal(tmp_path: Path) -> None:
    project, slug, _checkout = built(tmp_path)
    proc = subprocess.run(
        ["python3", str(Path(ticket.__file__)), "preflight", "deliver", slug[:4]],
        cwd=project, capture_output=True, text=True, check=False,
    )
    assert proc.returncode == ticket_cli.EXIT_BLOCKED
    assert "no passing gate stamp" in proc.stderr and "gate_run_on_dir(" in proc.stderr


def test_a_tip_that_does_not_contain_the_delivery_base_is_refused(tmp_path: Path) -> None:
    project, slug, checkout = built(tmp_path)
    stamp(checkout, project)
    (project / "upstream.py").write_text("U = 1\n")
    git(project, "add", "upstream.py")
    git(project, "commit", "-qm", "upstream moved on")
    (problem,) = ticket.delivery_problems(project, f"ticket/{slug}")
    assert "does not contain" in problem and "rebase it" in problem
