"""Ticket 0071: delivery deletes the delivered branch on origin.

Delivery removes `origin/<branch>` only when origin holds no commits outside the
local tip being discarded, with a lease pinned to the inspected remote SHA.
Every other outcome is a non-fatal `warning:` line on stderr — never an
exception after `main` has been published.
"""
from __future__ import annotations

import re
import subprocess
from pathlib import Path
from typing import Any

import pytest

from lib import gitio, ticket

pytestmark = pytest.mark.usefixtures("reviewed")

ROOT = Path(__file__).resolve().parent.parent
BRANCH = "ticket/0001-x"
MANUAL_COMMAND = "git push origin --delete ticket/0001-x"


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), *args], capture_output=True, text=True, check=True
    ).stdout.strip()


def _clone(bare: Path, dest: Path, name: str) -> Path:
    subprocess.run(["git", "clone", "-q", str(bare), str(dest)], check=True)
    _git(dest, "config", "user.email", f"{name}@x.c")
    _git(dest, "config", "user.name", name)
    return dest


def _remote_heads(repo: Path) -> set[str]:
    out = _git(repo, "ls-remote", "origin", "refs/heads/*")
    return {line.split("\t", 1)[1].removeprefix("refs/heads/") for line in out.splitlines() if line}


def _stub(status: str) -> str:
    return (
        f"status: {status}\nticket: 0001\ntitle: X\nbranch: {BRANCH}\n"
        "owner: dev@x.c\nupdated: 2026-12-17\n"
    )


def _solo(tmp_path: Path, *, push_branch: bool = True) -> tuple[Path, Path, Path]:
    """origin + dev clone whose `main` carries the claim stub and whose ticket
    branch (in a worktree) carries one feature commit. Returns (bare, dev, worktree)."""
    bare = tmp_path / "origin.git"
    subprocess.run(["git", "init", "--bare", "-q", str(bare)], check=True)
    dev = _clone(bare, tmp_path / "dev", "dev")
    tdir = dev / ".tickets" / "0001-x"
    tdir.mkdir(parents=True)
    (tdir / "status.md").write_text(_stub("claimed"), encoding="utf-8")
    _git(dev, "add", "-A")
    _git(dev, "commit", "-qm", "chore(ticket): 0001 claim")
    _git(dev, "push", "-q", "-u", "origin", "HEAD")

    worktree = dev / ".worktrees" / "0001-x"
    _git(dev, "worktree", "add", "-q", str(worktree), "-b", BRANCH)
    (worktree / "feature.py").write_text("VALUE = 1\n", encoding="utf-8")
    (worktree / ".tickets" / "0001-x" / "status.md").write_text(
        _stub("review-ready"), encoding="utf-8"
    )
    _git(worktree, "add", "-A")
    _git(worktree, "commit", "-qm", "feat: x")
    if push_branch:
        _git(worktree, "push", "-q", "origin", BRANCH)
    return bare, dev, worktree


def _deliver(dev: Path) -> None:
    """The Step 4 + Step 4c path: `deliver_commit()` then `deliver_publish()`."""
    ticket.deliver_commit(dev, BRANCH, "0001-x", "X")
    ticket.deliver_publish(dev, "0001-x", BRANCH)


def _push_foreign_commit(bare: Path, tmp_path: Path, branch: str, name: str) -> str:
    """Advance `origin/<branch>` from a second clone. Returns the new remote SHA."""
    other = _clone(bare, tmp_path / name, name)
    _git(other, "checkout", "-q", branch)
    (other / f"{name}.txt").write_text("fixup\n", encoding="utf-8")
    _git(other, "add", "-A")
    _git(other, "commit", "-qm", f"fixup from {name}")
    _git(other, "push", "-q", "origin", branch)
    return _git(other, "rev-parse", "HEAD")


def _warnings(err: str) -> list[str]:
    return [line for line in err.splitlines() if line.startswith("warning:")]


# ── FR-1: solo delivery deletes a contained remote branch ───────────────────

def test_solo_delivery_deletes_remote_branch(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _bare, dev, worktree = _solo(tmp_path)
    assert BRANCH in _remote_heads(dev)

    _deliver(dev)

    assert BRANCH not in _remote_heads(dev)
    assert not _git(dev, "branch", "--list", BRANCH)
    assert not worktree.exists()
    assert _warnings(capsys.readouterr().err) == []


def test_remote_behind_local_tip_is_still_deleted(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A branch pushed once and committed to since is contained in the local tip."""
    _bare, dev, worktree = _solo(tmp_path)
    (worktree / "feature.py").write_text("VALUE = 2\n", encoding="utf-8")
    _git(worktree, "commit", "-qam", "feat: more")

    _deliver(dev)

    assert BRANCH not in _remote_heads(dev)
    assert _warnings(capsys.readouterr().err) == []


# ── FR-2: batch delivery ────────────────────────────────────────────────────

def _batch(tmp_path: Path, *, push_batch: bool, push_members: bool,
           local_members: bool = True) -> tuple[Path, list[dict[str, str]]]:
    bare = tmp_path / "origin.git"
    subprocess.run(["git", "init", "--bare", "-q", str(bare)], check=True)
    repo = _clone(bare, tmp_path / "repo", "d")
    for number, slug in (("0001", "alpha"), ("0002", "beta")):
        tdir = repo / ".tickets" / f"{number}-{slug}"
        tdir.mkdir(parents=True)
        (tdir / "status.md").write_text(
            f"status: claimed\nticket: {number}\ntitle: {slug}\n"
            f"branch: ticket/{number}-{slug}\nowner: d@x.c\nupdated: 2026-12-17\n",
            encoding="utf-8",
        )
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "chore(ticket): claims")
    main = _git(repo, "rev-parse", "--abbrev-ref", "HEAD")
    _git(repo, "push", "-q", "-u", "origin", main)

    for member in ("ticket/0001-alpha", "ticket/0002-beta"):
        if push_members:
            _git(repo, "push", "-q", "origin", f"{main}:refs/heads/{member}")
        if local_members:
            _git(repo, "branch", member, main)

    _git(repo, "checkout", "-qb", "batch/0001-alpha")
    heads = []
    for number, slug in (("0001", "alpha"), ("0002", "beta")):
        tdir = repo / ".tickets" / f"{number}-{slug}"
        (tdir / "status.md").write_text(
            (tdir / "status.md").read_text(encoding="utf-8").replace("claimed", "review-ready"),
            encoding="utf-8",
        )
        (repo / f"{slug}.py").write_text("VALUE = 1\n", encoding="utf-8")
        _git(repo, "add", "-A")
        _git(repo, "commit", "-qm", f"feat: {number} {slug}")
        heads.append({"slug": f"{number}-{slug}", "title": slug, "head": _git(repo, "rev-parse", "HEAD")})
    if push_batch:
        _git(repo, "push", "-q", "origin", "batch/0001-alpha")
    _git(repo, "checkout", "-q", main)
    return repo, heads


def test_batch_delivery_deletes_batch_and_member_branches(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    repo, members = _batch(tmp_path, push_batch=True, push_members=True)
    assert {"batch/0001-alpha", "ticket/0001-alpha", "ticket/0002-beta"} <= _remote_heads(repo)

    ticket.deliver_squash_batch(repo, "batch/0001-alpha", members)

    assert _remote_heads(repo) & {"batch/0001-alpha", "ticket/0001-alpha", "ticket/0002-beta"} == set()
    assert _warnings(capsys.readouterr().err) == []


def test_batch_never_pushed_batch_branch_is_silent(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    repo, members = _batch(tmp_path, push_batch=False, push_members=True)

    ticket.deliver_squash_batch(repo, "batch/0001-alpha", members)

    assert _remote_heads(repo) & {"ticket/0001-alpha", "ticket/0002-beta"} == set()
    assert _warnings(capsys.readouterr().err) == []


# ── FR-3: a rejected main push touches nothing on origin ────────────────────

def test_rejected_main_push_keeps_remote_branch(tmp_path: Path) -> None:
    bare, dev, worktree = _solo(tmp_path)
    other = _clone(bare, tmp_path / "other", "other")
    (other / "unrelated.txt").write_text("x\n", encoding="utf-8")
    _git(other, "add", "-A")
    _git(other, "commit", "-qm", "other work")
    _git(other, "push", "-q", "origin", "HEAD")

    with pytest.raises(RuntimeError):
        _deliver(dev)

    assert BRANCH in _remote_heads(dev)
    assert _git(dev, "branch", "--list", BRANCH)
    assert worktree.is_dir()


# ── FR-4: origin carries commits outside the local tip ──────────────────────

def test_remote_ahead_of_local_tip_is_kept_with_warning(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    bare, dev, _worktree = _solo(tmp_path)
    remote_sha = _push_foreign_commit(bare, tmp_path, BRANCH, "reviewer")
    ticket.deliver_commit(dev, BRANCH, "0001-x", "X")
    local_tip = _git(dev, "rev-parse", f"refs/heads/{BRANCH}")  # the tip cleanup compares

    ticket.deliver_publish(dev, "0001-x", BRANCH)

    assert BRANCH in _remote_heads(dev)
    assert not _git(dev, "branch", "--list", BRANCH)  # local cleanup still ran
    (line,) = _warnings(capsys.readouterr().err)
    assert BRANCH in line and remote_sha in line and local_tip in line
    assert MANUAL_COMMAND in line


# ── FR-5: the delete is atomic against a concurrent push ────────────────────

def test_lease_rejects_branch_moved_after_check(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    bare, dev, _worktree = _solo(tmp_path)
    real_guard = gitio._consult_backend
    fired: list[tuple[str, ...]] = []

    def racing_guard(repo: Path, args: tuple[str, ...]) -> None:
        if "--delete" in args:
            fired.append(args)
            _push_foreign_commit(bare, tmp_path, BRANCH, f"racer{len(fired)}")
        real_guard(repo, args)

    monkeypatch.setattr(gitio, "_consult_backend", racing_guard)

    _deliver(dev)

    assert len(fired) == 1
    assert BRANCH in _remote_heads(dev)
    assert len(_warnings(capsys.readouterr().err)) == 1


# ── FR-6: nothing to delete is silent ───────────────────────────────────────

def test_no_remote_issues_no_delete(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    _git(repo, "config", "user.email", "d@x.c")
    _git(repo, "config", "user.name", "d")
    tdir = repo / ".tickets" / "0001-x"
    tdir.mkdir(parents=True)
    (tdir / "status.md").write_text(_stub("claimed"), encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "claim")
    main = _git(repo, "rev-parse", "--abbrev-ref", "HEAD")
    worktree = repo / ".worktrees" / "0001-x"
    _git(repo, "worktree", "add", "-q", str(worktree), "-b", BRANCH)
    (worktree / "feature.py").write_text("VALUE = 1\n", encoding="utf-8")
    _git(worktree, "add", "-A")
    _git(worktree, "commit", "-qm", "feat: x")
    _git(repo, "checkout", "-q", main)

    pushes: list[tuple[str, ...]] = []
    real_push = gitio.push

    def spy(repo_: Path, *args: str, **kwargs: Any) -> subprocess.CompletedProcess[str]:
        pushes.append(args)
        return real_push(repo_, *args, **kwargs)

    monkeypatch.setattr(gitio, "push", spy)

    ticket.deliver_squash(repo, BRANCH, "0001-x", "X")

    assert not any("--delete" in args for args in pushes)
    assert _warnings(capsys.readouterr().err) == []
    assert not _git(repo, "branch", "--list", BRANCH)


def test_batch_no_remote_issues_no_delete(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    repo, members = _batch(tmp_path, push_batch=False, push_members=False)
    _git(repo, "remote", "remove", "origin")
    pushes: list[tuple[str, ...]] = []
    real_push = gitio.push

    def spy(repo_: Path, *args: str, **kwargs: Any) -> subprocess.CompletedProcess[str]:
        pushes.append(args)
        return real_push(repo_, *args, **kwargs)

    monkeypatch.setattr(gitio, "push", spy)

    ticket.deliver_squash_batch(repo, "batch/0001-alpha", members)

    assert not any("--delete" in args for args in pushes)
    assert _warnings(capsys.readouterr().err) == []
    assert not _git(repo, "branch", "--list", "ticket/0001-alpha")


def test_branch_absent_on_origin_is_silent(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _bare, dev, _worktree = _solo(tmp_path, push_branch=False)

    _deliver(dev)

    assert _warnings(capsys.readouterr().err) == []
    assert not _git(dev, "branch", "--list", BRANCH)


# ── FR-7: delete failures never raise out of delivery ───────────────────────

def test_vetoed_delete_is_a_warning(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _bare, dev, _worktree = _solo(tmp_path)
    real_guard = gitio._consult_backend
    fired: list[tuple[str, ...]] = []

    def vetoing_guard(repo: Path, args: tuple[str, ...]) -> None:
        if "--delete" in args:
            fired.append(args)
            raise gitio.PushVetoed("delete refused by policy")
        real_guard(repo, args)

    monkeypatch.setattr(gitio, "_consult_backend", vetoing_guard)

    _deliver(dev)

    assert len(fired) == 1
    assert BRANCH in _remote_heads(dev)
    assert not _git(dev, "branch", "--list", BRANCH)
    assert any(
        r.get("event") == "delivered" and r.get("number") == 1 for r in ticket.ledger_read(dev)
    )
    (line,) = _warnings(capsys.readouterr().err)
    assert "delete refused by policy" in line
    assert MANUAL_COMMAND in line


def test_unreachable_origin_is_a_warning(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """origin becomes unreachable after `main` is published (network, auth): the
    real `ls-remote origin` fails, which must be reported, never read as "no
    such branch". The same failure covers a repo whose only remote is
    `upstream`: it reaches cleanup under `storage: local`, whose ledger never
    pushes, while in committed storage the ledger push fails first."""
    bare, dev, _worktree = _solo(tmp_path)
    real_local_cleanup = ticket._remove_worktree_and_branch

    def then_lose_origin(repo: Path, branch: str) -> None:
        real_local_cleanup(repo, branch)
        _git(repo, "remote", "set-url", "origin", str(tmp_path / "gone.git"))

    monkeypatch.setattr(ticket, "_remove_worktree_and_branch", then_lose_origin)

    _deliver(dev)

    assert BRANCH in _git(dev, "ls-remote", str(bare), f"refs/heads/{BRANCH}")
    (line,) = _warnings(capsys.readouterr().err)
    assert f"origin/{BRANCH}" in line
    assert MANUAL_COMMAND in line


# ── FR-9: no local tip means no delete ──────────────────────────────────────

def test_batch_members_only_on_origin_are_kept_with_warnings(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    repo, members = _batch(tmp_path, push_batch=False, push_members=True, local_members=False)

    ticket.deliver_squash_batch(repo, "batch/0001-alpha", members)

    assert {"ticket/0001-alpha", "ticket/0002-beta"} <= _remote_heads(repo)
    warned = _warnings(capsys.readouterr().err)
    assert len(warned) == 2
    assert any("ticket/0001-alpha" in w for w in warned)
    assert any("ticket/0002-beta" in w for w in warned)


def test_batch_members_nowhere_is_silent(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    repo, members = _batch(tmp_path, push_batch=False, push_members=False, local_members=False)

    ticket.deliver_squash_batch(repo, "batch/0001-alpha", members)

    assert _warnings(capsys.readouterr().err) == []


def test_same_named_tag_is_not_taken_for_the_local_tip(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """With the local branch gone, a tag of the same name must not stand in for
    its tip (git resolves `refs/tags/<name>` before `refs/heads/<name>`)."""
    repo, members = _batch(tmp_path, push_batch=False, push_members=True, local_members=False)
    _git(repo, "tag", "ticket/0001-alpha", "HEAD")

    ticket.deliver_squash_batch(repo, "batch/0001-alpha", members)

    assert "ticket/0001-alpha" in _remote_heads(repo)
    warned = [w for w in _warnings(capsys.readouterr().err) if "ticket/0001-alpha" in w]
    assert warned and "git push origin --delete ticket/0001-alpha" in warned[0]


def test_retry_after_local_branch_removed_does_not_raise(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _bare, dev, _worktree = _solo(tmp_path)
    ticket.deliver_commit(dev, BRANCH, "0001-x", "X")
    _git(dev, "worktree", "remove", "--force", str(dev / ".worktrees" / "0001-x"))
    _git(dev, "branch", "-D", BRANCH)

    ticket.deliver_publish(dev, "0001-x", BRANCH)

    assert BRANCH in _remote_heads(dev)
    assert any(BRANCH in w for w in _warnings(capsys.readouterr().err))


# ── NFR-2: cancel/abandon keep their unconditional delete ───────────────────

def test_cancel_helper_still_deletes_unconditionally(tmp_path: Path) -> None:
    bare, dev, _worktree = _solo(tmp_path)
    _push_foreign_commit(bare, tmp_path, BRANCH, "reviewer")

    ticket._remove_branch_and_worktree(dev, BRANCH, push=True)

    assert BRANCH not in _remote_heads(dev)


# ── FR-8: flow docs describe the conditional delete ─────────────────────────

def _section(path: Path, heading: str) -> str:
    text = path.read_text(encoding="utf-8")
    start = text.index(heading)
    nxt = re.search(r"^## ", text[start + len(heading):], re.MULTILINE)
    return text[start: start + len(heading) + nxt.start()] if nxt else text[start:]


DELIVER = ROOT / "context" / "flows" / "deliver-ticket.md"
BATCH = ROOT / "context" / "flows" / "autopilot-batch.md"


def test_doc_step3_preview_lists_conditional_remote_delete() -> None:
    step3 = _section(DELIVER, "## Step 3 — Confirm")
    preview = step3[: step3.index("Proceed? (yes/no)")]
    assert "delete <branch> on origin" in preview
    assert "only if origin has nothing beyond" in preview


def test_doc_step3_note_mentions_remote_delete() -> None:
    step3 = _section(DELIVER, "## Step 3 — Confirm")
    note = step3[step3.index("Proceed? (yes/no)"):]
    assert "branch on `origin`" in note


def test_doc_step35_states_pr_is_closed() -> None:
    step35 = _section(DELIVER, "## Step 3.5 — Push branch and open PR")
    assert "Closed" in step35 and "not merged" in step35.lower()


def test_doc_step4_deferred_sentence_lists_remote_delete() -> None:
    step4 = _section(DELIVER, "## Step 4 — Squash-merge")
    deferred = next(line for line in step4.splitlines() if "deferred to **Step 4c**" in line)
    assert "origin" in deferred


def test_doc_step4c_describes_conditional_remote_delete() -> None:
    step4c = _section(DELIVER, "## Step 4c — Publish and clean up")
    assert "origin holds no commits outside the local tip" in step4c
    assert "warning:" in step4c


def test_doc_batch_cleanup_states_guarantee() -> None:
    step5 = _section(BATCH, "## Step 5 — Batch deliver")
    assert "origin holds no commits outside the local tip being discarded" in step5
