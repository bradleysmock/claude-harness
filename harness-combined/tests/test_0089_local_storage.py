"""Ticket 0089 — the `local` backend, its exclusion, push guard, and mode rules."""
from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from lib import autopilot_watch, gitio, storage, ticket, ticket_deps, worktrees
from lib.storage import digest, exclude, migrate
from lib.storage.base import StorageConfigError, StorageError
from lib.storage.local import LocalStorage

pytestmark = pytest.mark.usefixtures("reviewed")

ROOT = Path(__file__).resolve().parent.parent


def git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), *args], capture_output=True, text=True, check=True
    ).stdout.strip()


def make_repo(top: Path, *, nested: bool = False, mode: str = "local") -> Path:
    """A repo with a bare origin; returns the project dir."""
    top.mkdir(parents=True)
    subprocess.run(["git", "init", "-q", "-b", "main", str(top)], check=True)
    git(top, "config", "user.email", "dev@x.c")
    git(top, "config", "user.name", "dev")
    project = top / "app" if nested else top
    (project / ".tickets").mkdir(parents=True)
    (project / ".tickets" / ".keep").write_text("", encoding="utf-8")
    (top / ".gitignore").write_text(".worktrees/\n.harness/\n", encoding="utf-8")
    if mode != "committed":
        (project / ".harness.toml").write_text(f'[tickets]\nstorage = "{mode}"\n', encoding="utf-8")
    git(top, "add", "-A")
    git(top, "commit", "-qm", "seed")
    bare = top.parent / f"{top.name}-origin.git"
    subprocess.run(["git", "init", "--bare", "-q", "-b", "main", str(bare)], check=True)
    git(top, "remote", "add", "origin", str(bare))
    git(top, "push", "-q", "-u", "origin", "main")
    return project


SECRET = "the-secret-design-sentence"


def claim_and_design(project: Path, name: str = "widget") -> tuple[str, Path]:
    slug = ticket.claim(project, name, name.title(), push=True)
    directory = storage.get_backend(project).ticket_dir(project, slug)
    assert directory is not None
    for doc in digest.DOCUMENTS:
        (directory / doc).write_text(f"# {doc}\n{SECRET}\n", encoding="utf-8")
    return slug, directory


def remote_dump(project: Path) -> str:
    """Every path and every blob on the bare origin."""
    bare = Path(git(project, "remote", "get-url", "origin"))
    out = [git(bare, "for-each-ref", "--format=%(refname)")]
    for line in git(bare, "rev-list", "--all", "--objects").splitlines():
        sha, _, path = line.partition(" ")
        out.append(path)
        if git(bare, "cat-file", "-t", sha) == "blob":
            out.append(git(bare, "cat-file", "-p", sha))
    return "\n".join(out)


def worktree(project: Path, slug: str) -> Path:
    found = worktrees.project_dir(project, f"ticket/{slug}")
    assert found is not None
    return found


@pytest.fixture(params=[False, True], ids=["flat", "nested"])
def project(request: pytest.FixtureRequest, tmp_path: Path) -> Path:
    return make_repo(tmp_path / "repo", nested=request.param)


# ── FR-4: local tickets are untracked and verified ignored ───────────────────

def test_local_ticket_lives_in_the_main_checkout_and_stays_untracked(project: Path) -> None:
    slug, directory = claim_and_design(project)
    assert directory == project.resolve() / ".tickets" / "local" / slug
    assert git(project, "status", "--porcelain") == ""
    backend = storage.get_backend(project)
    assert backend.ticket_dir(worktree(project, slug), slug) == directory
    assert backend.publish(project, slug, "chore(ticket): design", push=True).status == "nothing"


def test_a_missing_exclude_blocks_claim_and_write(project: Path) -> None:
    slug, _directory = claim_and_design(project)
    exclude.remove(project.resolve())
    with pytest.raises(StorageError, match="not ignored"):
        ticket.claim(project, "other", "Other")
    with pytest.raises(StorageError, match="not ignored"):
        storage.get_backend(project).control_set(project, slug, "effort", "small")


# ── FR-6: numbering ──────────────────────────────────────────────────────────

def test_numbers_follow_both_ledgers_and_the_local_one_is_never_pushed(tmp_path: Path) -> None:
    project = make_repo(tmp_path / "repo")
    gitio.ledger_append(project, lambda records: ([{"event": "claim", "number": 7}], None))
    slug = ticket.claim(project, "widget", "Widget", push=True)
    assert slug == "0008-widget"
    assert ticket.claim(project, "next", "Next") == "0009-next"
    assert git(project, "rev-parse", "--verify", "refs/harness/tickets-local")
    assert "tickets-local" not in git(project, "ls-remote", "origin")
    assert "widget" not in git(project, "show", "origin/harness-tickets:ledger.jsonl")


# ── FR-5: approval is a digest, and it gates build and delivery ──────────────

def test_approval_absent_corrupt_edited_and_reapproved(project: Path) -> None:
    slug, directory = claim_and_design(project)
    backend = storage.get_backend(project)
    for phase in ("build", "deliver"):
        assert backend.preflight(project, slug, phase)
    backend.approve(project, slug)
    assert backend.preflight(project, slug, "build") == []
    assert backend.verify_approval(project, slug) == []
    (directory / "solution.md").write_bytes(f"# solution.md\r\n{SECRET}\r\n".encode())
    assert backend.verify_approval(project, slug) == []  # newline form only
    (directory / "solution.md").write_text("changed\n", encoding="utf-8")
    assert "changed since" in backend.verify_approval(project, slug)[0]
    (directory / "approval.json").write_text("{", encoding="utf-8")
    assert "cannot be verified" in backend.verify_approval(project, slug)[0]
    backend.approve(project, slug)
    backend.control_delete(project, slug, "approval")  # what /refine does
    assert backend.verify_approval(project, slug)


# ── FR-3: every harness push is checked ──────────────────────────────────────

@pytest.mark.parametrize("nested", [False, True], ids=["flat", "nested"])
def test_a_ticket_file_forced_into_history_blocks_every_push(tmp_path: Path, nested: bool) -> None:
    project = make_repo(tmp_path / "repo", nested=nested)
    slug, directory = claim_and_design(project)
    git(project, "add", "-f", str(directory / "problem.md"))
    git(project, "commit", "-qm", "oops")
    git(project, "rm", "-q", "-r", "--cached", ".tickets/local")
    git(project, "commit", "-qm", "removed again")  # still in the pushed range
    for push in (
        lambda: gitio.push(project),
        lambda: gitio.push(project, "origin", "main"),
        lambda: gitio.push(project, "-u", "origin", "main"),
        lambda: gitio.push(project, "origin", "HEAD:refs/heads/other"),
    ):
        with pytest.raises(gitio.PushVetoed, match="ticket path"):
            push()
    assert SECRET not in remote_dump(project)


def test_a_git_error_or_unknown_push_form_blocks(tmp_path: Path) -> None:
    project = make_repo(tmp_path / "repo")
    with pytest.raises(gitio.PushVetoed):
        gitio.push(project, "origin", "no-such-rev")
    with pytest.raises(gitio.PushVetoed):
        gitio.push(project, "--all", "origin")


# ── FR-2: the whole lifecycle leaves the remote clean ────────────────────────

def test_local_lifecycle_never_sends_documents(project: Path) -> None:
    slug, directory = claim_and_design(project)
    backend = storage.get_backend(project)
    backend.approve(project, slug)
    code = worktree(project, slug)
    (code / "feature.py").write_text("x = 1\n", encoding="utf-8")
    git(code, "add", "feature.py")
    git(code, "commit", "-qm", "feat: x")
    backend.set_status(project, slug, "review-ready", push=True)
    assert ticket.list_tickets(project)[0]["status"] == "review-ready"
    gitio.push_current_branch(code)
    assert not backend.capabilities.may_publish_documents

    ticket.deliver_squash(project, f"ticket/{slug}", slug, "Widget")
    archived = project / ".tickets" / "local" / "completed" / slug
    assert "status: done" in (archived / "status.md").read_text(encoding="utf-8")
    assert not directory.exists()

    ticket.reopen(project, slug, push=True)
    assert backend.ticket_dir(project, slug) == directory.resolve()
    ticket.cancel(project, slug)
    other, _ = claim_and_design(project, "second")
    ticket.abandon(project, other)
    for folder, name in (("cancelled", slug), ("abandoned", other)):
        assert (project / ".tickets" / "local" / folder / name / "solution.md").is_file()
    dump = remote_dump(project)
    assert SECRET not in dump and ".tickets/local" not in dump
    assert git(project, "status", "--porcelain", "--untracked-files=no") == ""


def test_refine_marker_halts_batch_delivery_in_local_mode(project: Path) -> None:
    slug, _directory = claim_and_design(project)
    storage.get_backend(project).control_set(project, slug, "marker.refine-touched", "x")
    head = git(project, "rev-parse", f"ticket/{slug}")
    with pytest.raises(RuntimeError, match="refine-touched"):
        ticket.deliver_squash_batch(project, "batch/x", [{"slug": slug, "title": "t", "head": head}])


# ── FR-1: mode precedence and unexplained changes ────────────────────────────

def _override(project: Path, text: str = '[tickets]\nstorage = "local"\n') -> Path:
    path = project / ".harness" / "local.toml"
    path.parent.mkdir(exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def test_override_added_without_migration_fails(tmp_path: Path) -> None:
    project = make_repo(tmp_path / "repo", mode="committed")
    _override(project)
    with pytest.raises(StorageConfigError, match="without a migration"):
        storage.get_backend(project)


def test_override_may_only_tighten_to_local(tmp_path: Path) -> None:
    project = make_repo(tmp_path / "repo")
    _override(project, '[tickets]\nstorage = "committed"\n')
    with pytest.raises(StorageConfigError):
        storage.get_backend(project)


def test_vanished_setting_and_removed_override_fail(tmp_path: Path) -> None:
    project = make_repo(tmp_path / "repo")
    claim_and_design(project)
    (project / ".harness.toml").unlink()
    with pytest.raises(StorageConfigError, match="without a new epoch"):
        storage.get_backend(project)


def test_local_setting_over_committed_tickets_fails(tmp_path: Path) -> None:
    project = make_repo(tmp_path / "repo")
    archived = project / ".tickets" / "completed" / "0001-old"
    archived.mkdir(parents=True)
    (archived / "status.md").write_text("status: done\n", encoding="utf-8")
    with pytest.raises(StorageConfigError, match="committed tickets exist"):
        storage.get_backend(project)


def test_recorded_state_is_written_only_when_it_matters(tmp_path: Path) -> None:
    committed = make_repo(tmp_path / "a" / "repo", mode="committed")
    storage.get_backend(committed)
    assert not (committed / ".harness" / "storage.json").exists()
    local = make_repo(tmp_path / "b" / "repo")
    storage.get_backend(local)
    assert json.loads((local / ".harness" / "storage.json").read_text())["mode"] == "local"


# ── FR-13: setup choices and warnings ────────────────────────────────────────

def test_setup_selects_local_with_warnings_and_refuses_existing_tickets(tmp_path: Path) -> None:
    project = make_repo(tmp_path / "repo", mode="committed")
    report = migrate.setup(project, "local")
    assert any("lost with this clone" in line and "invisible" in line for line in report.lines)
    assert storage.get_backend(project).name == "local"
    used = make_repo(tmp_path / "b" / "repo", mode="committed")
    ticket.claim(used, "widget", "Widget", push=True)
    with pytest.raises(migrate.MigrationError, match="already has tickets"):
        migrate.setup(used, "local")
    init = (ROOT / "commands" / "init.md").read_text(encoding="utf-8")
    assert "lost with the clone" in init and "invisible to others" in init


def test_an_incomplete_backend_is_rejected_by_setup_and_migration(tmp_path: Path) -> None:
    project = make_repo(tmp_path / "repo", mode="committed")
    storage.register("local", LocalStorage, complete=False)
    try:
        with pytest.raises(migrate.MigrationError, match="complete"):
            migrate.setup(project, "local")
        with pytest.raises(migrate.MigrationError, match="complete"):
            migrate.migrate(project, "local", apply=True)
        assert not (project / ".harness.toml").exists()
    finally:
        storage.register("local", LocalStorage, complete=True)


# ── FR-5 / FR-6: single delivery sees the marker; concurrent claims ──────────

def test_refine_marker_is_visible_to_single_delivery(tmp_path: Path) -> None:
    project = make_repo(tmp_path / "repo")
    slug, _directory = claim_and_design(project)
    backend = storage.get_backend(project)
    backend.control_set(project, slug, "marker.refine-touched", "revised")
    assert backend.control_get(project, slug, "marker.refine-touched") == "revised\n"
    with pytest.raises(StorageError):
        backend.control_get(project, "9999", "marker.refine-touched")


def test_concurrent_claims_get_distinct_numbers(tmp_path: Path) -> None:
    project = make_repo(tmp_path / "repo")
    with ThreadPoolExecutor(max_workers=4) as pool:
        slugs = list(pool.map(lambda n: ticket.claim(project, f"w{n}", "W"), range(4)))
    assert sorted(slug[:4] for slug in slugs) == ["0001", "0002", "0003", "0004"]


# ── FR-14: the watcher dispatches once per approval digest ───────────────────

def test_watcher_dispatches_only_a_verified_approval_once(tmp_path: Path) -> None:
    project = make_repo(tmp_path / "repo")
    slug, directory = claim_and_design(project)
    backend = storage.get_backend(project)
    backend.set_status(project, slug, "solution")
    assert autopilot_watch.find_dispatchable(project) == []  # never approved
    backend.approve(project, slug)
    found = autopilot_watch.find_dispatchable(project)
    assert [t.number for t in found] == [slug[:4]]
    key = (found[0].number, found[0].approved_commit)
    assert autopilot_watch.find_dispatchable(project, {key}) == []
    (directory / "solution.md").write_text("edited\n", encoding="utf-8")
    assert autopilot_watch.find_dispatchable(project) == []
    (directory / "approval.json").write_text("{", encoding="utf-8")
    assert autopilot_watch.find_dispatchable(project) == []
    backend.approve(project, slug)
    assert autopilot_watch.find_dispatchable(project, {key})  # a new digest


# ── FR-2: publishing steps consult the mode; readers work in local ───────────

@pytest.mark.parametrize(
    "document",
    [
        "context/flows/deliver-ticket.md",
        "commands/gate.md",
        "commands/changelog.md",
        "skills/critique/SKILL.md",
    ],
)
def test_publishing_steps_ask_may_publish(document: str) -> None:
    assert "may-publish" in (ROOT / document).read_text(encoding="utf-8")


def test_each_reader_and_hook_sees_local_tickets(tmp_path: Path) -> None:
    project = make_repo(tmp_path / "repo")
    slug, directory = claim_and_design(project)
    backend = storage.get_backend(project)
    assert backend.dirty_state(project) == []
    assert guard_hook.unpushed_ledger_commits(project) == []  # never asked to push
    assert guard_hook.dirty_ticket_files(project) == []
    backend.set_status(project, slug, "review-ready")
    assert [c.ticket_dir.name for c in stop_gate.discover_tickets_to_gate(project)] == [slug]
    assert backend.classify_path(project, str(directory / "problem.md")) == "ticket"
    assert slug[:4] in ticket_deps.load_project_statuses(project)
    assert backend.slug_at(project, "HEAD", slug[:4]) == slug


def _hook(name: str):
    spec = importlib.util.spec_from_file_location(f"{name}_0089", ROOT / "hooks" / f"{name}.py")
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


guard_hook = _hook("ticket_commit_guard")
stop_gate = _hook("stop_full_gate")
