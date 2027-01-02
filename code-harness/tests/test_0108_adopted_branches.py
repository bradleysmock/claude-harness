"""Ticket 0108 FR-3 to FR-8, FR-10: consumers of the ledger's `branch` lines.

Tickets are claimed through the real CLI path in temp repos; a `branch` line is
appended through `ledger_append` and pushed, as the projects that adopt
branches do."""
from __future__ import annotations

import subprocess
from pathlib import Path

import pytest
from gh_support import claim, git, install, make_github, make_repo
from review_support import clean_round
from test_0099_hook import _batch, run_hook, stamp

from lib import (
    autopilot_watch,
    gate_stamp,
    gitio,
    retired_tests,
    storage,
    ticket,
    worktrees,
)
from lib.storage import layout
from lib.storage.base import StorageReadError

ROOT = Path(__file__).resolve().parent.parent


def adopt(project: Path, number: int, branch: str) -> None:
    line = {"event": "branch", "number": number, "branch": branch, "ts": gitio.now()}
    ticket.ledger_append(project, lambda _records: ([line], None), push=True)


def adopted_worktree(project: Path, slug: str, branch: str) -> Path:
    """A worktree on ``branch``, forked from the claim branch, adopted on the ledger."""
    checkout = worktrees.create(project, branch, f"ticket/{slug}")
    adopt(project, int(slug[:4]), branch)
    return checkout / worktrees.project_offset(project)


def status_file(project_dir: Path, slug: str) -> Path:
    return project_dir / layout.TICKETS_DIR / slug / "status.md"


def set_status_file(project_dir: Path, slug: str, status: str) -> None:
    path = status_file(project_dir, slug)
    path.write_text(layout.stamp_status(path.read_text(encoding="utf-8"), status), encoding="utf-8")


def status_of(project_dir: Path, slug: str) -> str:
    return layout.parse_fields(status_file(project_dir, slug).read_text(encoding="utf-8"))["status"]


def claim_wt(project: Path, slug: str) -> Path:
    checkout = worktrees.find(project, f"ticket/{slug}")
    assert checkout is not None
    return checkout / worktrees.project_offset(project)


@pytest.fixture
def git_only_path(tmp_path: Path) -> str:
    """A PATH holding git but no gate tool (as in the 0099 hook tests)."""
    bin_dir = tmp_path / "git-only"
    bin_dir.mkdir()
    real = subprocess.run(["which", "git"], capture_output=True, text=True, check=True).stdout.strip()
    (bin_dir / "git").symlink_to(real)
    return str(bin_dir)


@pytest.fixture
def committed(tmp_path: Path) -> Path:
    return make_repo(tmp_path / "repo", nested=True)


@pytest.fixture(params=["committed", "github"])
def project(request, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    if request.param == "github":
        install(tmp_path, monkeypatch)
        return make_github(tmp_path / "repo", nested=True)
    return make_repo(tmp_path / "repo", nested=True)


# ── FR-3, FR-4: list_tickets ────────────────────────────────────────────────

def test_list_reports_the_adopted_worktrees_status_and_branches(committed: Path) -> None:
    slug, _ = claim(committed, "widget")
    impl = adopted_worktree(committed, slug, "ticket/0001-impl")
    set_status_file(claim_wt(committed, slug), slug, "solution")
    set_status_file(impl, slug, "implementing")
    [record] = [r for r in ticket.list_tickets(committed) if r["number"] == "0001"]
    assert record["status"] == "implementing"  # the latest adoption wins
    assert record["branches"] == ["ticket/0001-impl", f"ticket/{slug}"]
    assert record["branch"] == f"ticket/{slug}"


def test_closed_and_completed_records_keep_one_branch(committed: Path) -> None:
    slug, _ = claim(committed, "widget")
    impl = adopted_worktree(committed, slug, "ticket/0001-impl")
    set_status_file(impl, slug, "review-ready")
    ticket.cancel(committed, slug)
    [record] = [r for r in ticket.list_tickets(committed) if r["number"] == "0001"]
    assert record["status"] == "cancelled"
    assert record["branches"] == [record["branch"]]


# ── FR-3: CommittedStorage.ticket_dir and control_set ───────────────────────

@pytest.mark.parametrize("adopted", ["ticket/0001-impl", "ticket/0001-widget-impl"])
@pytest.mark.parametrize("ident", ["0001", "0001-widget"])
def test_control_set_from_main_reaches_the_adopted_copy(
        committed: Path, adopted: str, ident: str) -> None:
    slug, _ = claim(committed, "widget")
    impl = adopted_worktree(committed, slug, adopted)
    backend = storage.get_backend(committed)
    backend.control_set(committed, ident, "status", "implementing")
    assert status_of(impl, slug) == "implementing"
    assert status_of(claim_wt(committed, slug), slug) == "claimed"


def test_control_set_reaches_the_adopted_copy_without_the_claim_worktree(committed: Path) -> None:
    slug, _ = claim(committed, "widget")
    impl = adopted_worktree(committed, slug, "ticket/0001-impl")
    git(committed, "worktree", "remove", "--force", str(claim_wt(committed, slug).parent))
    storage.get_backend(committed).control_set(committed, "0001", "status", "implementing")
    assert status_of(impl, slug) == "implementing"


def test_another_slug_keeps_todays_lookup(committed: Path) -> None:
    slug, _ = claim(committed, "widget")
    adopted_worktree(committed, slug, "ticket/0001-impl")
    assert storage.get_backend(committed).ticket_dir(committed, "0001-other") is None


def test_one_branch_makes_no_ledger_read(committed: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    slug, _ = claim(committed, "widget")
    backend = storage.get_backend(committed)

    def boom(_project: Path) -> list[dict]:
        raise AssertionError("ledger read")
    monkeypatch.setattr(type(backend), "ledger_read", lambda self, p: boom(p))
    assert backend.ticket_dir(committed, "0001") == status_file(claim_wt(committed, slug), slug).parent


def test_an_unreadable_ledger_fails_closed_when_triggered(
        committed: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    slug, _ = claim(committed, "widget")
    adopted_worktree(committed, slug, "ticket/0001-impl")
    backend = storage.get_backend(committed)

    def unreadable(self, _project: Path) -> list[dict]:
        raise StorageReadError("ledger unreadable")
    monkeypatch.setattr(type(backend), "ledger_read", unreadable)
    with pytest.raises(StorageReadError):
        backend.ticket_dir(committed, "0001")


def test_a_closed_ticket_ignores_the_leftover_adopted_worktree(committed: Path) -> None:
    slug, _ = claim(committed, "widget")
    adopted_worktree(committed, slug, "ticket/0001-impl")
    ticket.cancel(committed, slug)
    # cancelled tickets are archived on the ledger branch: no directory anywhere
    assert storage.get_backend(committed).ticket_dir(committed, "0001") is None


def test_one_branch_without_a_worktree_makes_no_ledger_read(
        committed: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    slug, _ = claim(committed, "widget")
    git(committed, "worktree", "remove", "--force", str(claim_wt(committed, slug).parent))
    backend = storage.get_backend(committed)

    def boom(self, _project: Path) -> list[dict]:
        raise AssertionError("ledger read")
    monkeypatch.setattr(type(backend), "ledger_read", boom)
    assert backend.ticket_dir(committed, "0001") is None


def _deliver(project: Path, slug: str, impl: Path) -> None:
    """Deliver through the squash path, the adopted worktree left behind."""
    ticket.deliver_squash(project, f"ticket/{slug}", slug, "Widget")
    assert impl.is_dir()


@pytest.mark.usefixtures("reviewed")
def test_a_delivered_ticket_reads_from_completed(committed: Path) -> None:
    slug, _ = claim(committed, "widget")
    impl = adopted_worktree(committed, slug, "ticket/0001-impl")
    set_status_file(impl, slug, "implementing")
    _deliver(committed, slug, impl)
    found = storage.get_backend(committed).ticket_dir(committed, "0001")
    assert found == committed / layout.TICKETS_DIR / layout.COMPLETED / slug
    [record] = [r for r in ticket.list_tickets(committed) if r["number"] == "0001"]
    assert record["completed"] is True and record["status"] != "implementing"
    assert record["branches"] == [record["branch"]]


def test_cancel_archives_the_adopted_documents(committed: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    slug, _ = claim(committed, "widget")
    impl = adopted_worktree(committed, slug, "ticket/0001-impl")
    (impl / layout.TICKETS_DIR / slug / "solution.md").write_text("# adopted\n", encoding="utf-8")
    backend = storage.get_backend(committed)
    seen: dict[str, str] = {}
    real = type(backend).ledger_close

    def capture(self, project: Path, event: dict, docs: dict[str, str], *, push: bool = True) -> None:
        seen.update(docs)
        real(self, project, event, docs, push=push)
    monkeypatch.setattr(type(backend), "ledger_close", capture)
    ticket.cancel(committed, slug)
    assert seen.get("solution.md") == "# adopted\n"


# ── FR-3: the autopilot watcher stays on the claim branch ───────────────────

def test_the_watcher_does_not_dispatch_an_adopted_worktree(committed: Path) -> None:
    slug, _ = claim(committed, "widget")
    impl = adopted_worktree(committed, slug, "ticket/0001-impl")
    git(committed, "worktree", "remove", "--force", str(claim_wt(committed, slug).parent))
    set_status_file(impl, slug, "solution")
    found = autopilot_watch.scan_worktree_tickets(committed)
    assert all(info.worktree_dir.resolve() != impl.parent.resolve() for info in found)


# ── FR-5, FR-6: the Stop hook ───────────────────────────────────────────────

def _review_ready_adopted(project: Path) -> tuple[str, Path]:
    slug, _ = claim(project, "widget")
    impl = adopted_worktree(project, slug, "ticket/0001-impl")
    storage.get_backend(project).control_set(project, slug, "status", "review-ready")
    if storage.get_backend(project).name == "committed":
        # the claim worktree's copy stays behind; the adopted one is live
        assert status_of(claim_wt(project, slug), slug) == "claimed"
    return slug, impl


def test_the_hook_gates_a_review_ready_adopted_worktree(project: Path, git_only_path: str) -> None:
    slug, impl = _review_ready_adopted(project)
    code, err = run_hook(project, git_only_path)
    assert code == 2 and slug in err and "ticket/0001-impl" in err and "no stamp" in err
    stamp(impl, project)
    if storage.get_backend(project).name == "committed":
        assert run_hook(project, git_only_path) == (0, "")


def test_a_delivered_ticket_is_not_gated(committed: Path, git_only_path: str) -> None:
    _slug, _impl = _review_ready_adopted(committed)
    ticket.ledger_append(committed, lambda _r: ([{"event": "delivered", "number": 1,
                                                  "ts": gitio.now()}], None), push=True)
    git(committed, "worktree", "remove", "--force", str(claim_wt(committed, _slug).parent))
    assert run_hook(committed, git_only_path) == (0, "")


def test_two_review_ready_worktrees_get_two_headers(committed: Path, git_only_path: str) -> None:
    slug, _impl = _review_ready_adopted(committed)
    set_status_file(claim_wt(committed, slug), slug, "review-ready")
    code, err = run_hook(committed, git_only_path)
    assert code == 2
    assert err.count(f"--- {slug} ---") == 2
    assert f"--- {slug} ---\nbranch: ticket/0001-impl\n" in err
    assert f"--- {slug} ---\nbranch: ticket/{slug}\n" in err


def test_an_unadopted_ticket_branch_is_skipped(committed: Path, git_only_path: str) -> None:
    worktrees.create(committed, "ticket/0999-x", "HEAD")
    assert run_hook(committed, git_only_path) == (0, "")


def test_an_unreadable_ledger_blocks_only_when_needed(committed: Path, git_only_path: str) -> None:
    claim(committed, "widget")
    git(committed, "update-ref", "refs/remotes/origin/harness-tickets",
        git(committed, "hash-object", "-w", "--stdin"))  # not a commit: unreadable
    assert run_hook(committed, git_only_path) == (0, "")  # every worktree has its own status
    worktrees.create(committed, "ticket/0999-x", "HEAD")
    code, err = run_hook(committed, git_only_path)
    assert code == 2 and "harness-tickets" in err


def test_an_adopted_worktree_of_a_batch_member_is_not_gated_twice(
        committed: Path, git_only_path: str) -> None:
    slug, _impl = _review_ready_adopted(committed)
    batch_project = _batch(committed, [slug])
    set_status_file(batch_project, slug, "review-ready")
    code, err = run_hook(committed, git_only_path)
    assert code == 2 and f"--- batch-{slug} ---" in err and "ticket/0001-impl" not in err
    stamp(batch_project, committed)
    assert run_hook(committed, git_only_path) == (0, "")


def test_the_sentinel_narrows_to_an_adopted_worktree(committed: Path, git_only_path: str) -> None:
    slug, _impl = _review_ready_adopted(committed)
    other, _ = claim(committed, "other")
    ticket.set_status(claim_wt(committed, other), other, "review-ready")
    (committed / ".tickets" / ".active").write_text(slug + "\n")
    code, err = run_hook(committed, git_only_path)
    assert code == 2 and "ticket/0001-impl" in err and other not in err


# ── FR-7: retirements on adopted branches ───────────────────────────────────

def _retire(project: Path, branch: str) -> Path:
    t = ticket._retired_root(project)
    t.mkdir(parents=True, exist_ok=True)
    retired_tests.ensure_ignored(t)
    retired_tests.add(t, branch, ["tests/test_x.py::test_y"], "on purpose", "a@b")
    return t


def test_cancel_clears_the_adopted_branchs_retirements(committed: Path) -> None:
    slug, _ = claim(committed, "widget")
    adopted_worktree(committed, slug, "ticket/0001-impl")
    t = _retire(committed, "ticket/0001-impl")
    ticket.cancel(committed, slug)
    assert [e for e in retired_tests.load(t) if e.branch == "ticket/0001-impl"] == []


def test_deliver_publish_clears_the_adopted_branchs_retirements(
        committed: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    slug, _ = claim(committed, "widget")
    adopted_worktree(committed, slug, "ticket/0001-impl")
    t = _retire(committed, "ticket/0001-impl")
    monkeypatch.setattr(gitio, "push_current_branch", lambda _repo: True)
    monkeypatch.setattr(ticket, "_cleanup_delivered", lambda _repo, _branch: None)
    ticket.deliver_publish(committed, slug, f"ticket/{slug}")
    assert [e for e in retired_tests.load(t) if e.branch == "ticket/0001-impl"] == []


def test_deliver_publish_falls_back_to_the_claim_branch_on_a_ledger_error(
        committed: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    slug, _ = claim(committed, "widget")
    adopted_worktree(committed, slug, "ticket/0001-impl")
    t = _retire(committed, "ticket/0001-impl")
    _retire(committed, f"ticket/{slug}")
    real = ticket.ledger_read
    calls = {"n": 0}

    def first_fails(repo: Path) -> list[dict]:
        calls["n"] += 1
        if calls["n"] == 1:
            raise StorageReadError("ledger unreadable")
        return real(repo)
    monkeypatch.setattr(ticket, "ledger_read", first_fails)
    monkeypatch.setattr(gitio, "push_current_branch", lambda _repo: True)
    monkeypatch.setattr(ticket, "_cleanup_delivered", lambda _repo, _branch: None)
    ticket.deliver_publish(committed, slug, f"ticket/{slug}")
    branches = {e.branch for e in retired_tests.load(t)}
    assert f"ticket/{slug}" not in branches and "ticket/0001-impl" in branches
    assert "ledger unreadable" in capsys.readouterr().err


# ── Ticket 0111: an adopted branch's retirements in a batch delivery ────────

def _adopted_batch(project: Path, adopter: int) -> tuple[list[dict], Path]:
    """A two-member batch, ``[alpha, beta]``, where member ``adopter`` adopted
    ``ticket/<nnnn>-impl``. Both delivery checks are met for real: the batch is
    reviewed, and stamped after the retirements so the stamp covers them (the
    ``reviewed`` fixture would re-stamp without them and be refused)."""
    slugs = [claim(project, "alpha")[0], claim(project, "beta")[0]]
    adopted = f"ticket/{slugs[adopter][:4]}-impl"
    adopted_worktree(project, slugs[adopter], adopted)
    first, second = slugs
    batch = worktrees.create(project, f"batch/{first}", f"ticket/{first}")
    batch_project = batch / worktrees.project_offset(project)
    # What a real batch's member import leaves on the tip.
    git(batch, "checkout", f"ticket/{second}", "--",
        str(batch_project / layout.TICKETS_DIR / second))
    members = []
    for slug in slugs:
        (batch_project / f"{slug[5:]}.py").write_text("VALUE = 1\n", encoding="utf-8")
        git(batch, "add", "-A")
        git(batch, "commit", "-qm", f"feat: {slug}")
        members.append({"slug": slug, "title": slug, "head": git(batch, "rev-parse", "HEAD")})
    clean_round(project, first, "batch", branch=f"batch/{first}", members=slugs)
    t = _retire(project, adopted)
    for branch in (f"ticket/{first}", f"ticket/{second}", f"batch/{first}", "ticket/other"):
        _retire(project, branch)
    gate_stamp.record(batch_project, worktrees.main_project_dir(project),
                      gate_stamp.digest(batch_project), "promote", [], branch=f"batch/{first}")
    return members, t


def _deliver_batch(project: Path, members: list[dict], monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(gitio, "push_current_branch", lambda _repo: True)
    monkeypatch.setattr(ticket, "_cleanup_delivered", lambda _repo, _branch: None)
    ticket.deliver_squash_batch(project, f"batch/{members[0]['slug']}", members)


def test_batch_delivery_clears_the_adopted_branchs_retirements(
        committed: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    members, t = _adopted_batch(committed, adopter=0)
    _deliver_batch(committed, members, monkeypatch)
    assert {e.branch for e in retired_tests.load(t)} == {"ticket/other"}


@pytest.mark.parametrize("adopter", [0, 1])
def test_batch_delivery_falls_back_to_the_claim_branches_on_a_ledger_error(
        committed: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
        adopter: int) -> None:
    members, t = _adopted_batch(committed, adopter)
    real = ticket.ledger_read
    calls = {"n": 0}

    def first_fails(repo: Path) -> list[dict]:  # the first member's _branches_to_clear
        calls["n"] += 1
        if calls["n"] == 1:
            raise StorageReadError("ledger unreadable")
        return real(repo)
    monkeypatch.setattr(ticket, "ledger_read", first_fails)
    _deliver_batch(committed, members, monkeypatch)
    adopted = f"ticket/{members[adopter]['slug'][:4]}-impl"
    # One member's ledger error keeps only its own adopted branch's entries.
    expected = {"ticket/other", adopted} if adopter == 0 else {"ticket/other"}
    assert {e.branch for e in retired_tests.load(t)} == expected
    err = capsys.readouterr().err
    assert "ledger unreadable" in err
    assert members[0]["slug"] in err and members[1]["slug"] not in err


# ── FR-8: migration keeps branch lines ──────────────────────────────────────

@pytest.mark.usefixtures("reviewed")
def test_migration_keeps_branch_lines_both_ways(tmp_path: Path) -> None:
    from test_0089_local_storage import make_repo as make_moded

    from lib.storage import migrate
    from lib.storage.local import LOCAL_LEDGER
    project = make_moded(tmp_path / "repo", mode="committed")
    slug = ticket.claim(project, "widget", "Widget", push=True)
    adopt(project, 1, "ticket/0001-impl")
    ticket.cancel(project, slug)

    def branch_lines(records: list[dict]) -> list[str]:
        return [r["branch"] for r in records if r.get("event") == "branch"]

    assert migrate.migrate(project, "local", apply=True).applied
    local = gitio.ledger_read(project, LOCAL_LEDGER)
    assert branch_lines(local) == ["ticket/0001-impl"]
    assert migrate.migrate(project, "committed", apply=True, confirm=True).applied
    assert branch_lines(gitio.ledger_read(project)) == ["ticket/0001-impl"]


# ── FR-10: the reference ────────────────────────────────────────────────────

def test_the_reference_documents_the_branch_line() -> None:
    text = (ROOT / "context" / "harness-reference.md").read_text(encoding="utf-8")
    assert '"event": "branch"' in text
    assert "claims no number" in text and "pushed" in text
