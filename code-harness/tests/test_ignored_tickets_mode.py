"""A repository that git-ignores `.tickets/` runs in `local` mode without a setting.

When git ignores ticket paths and tracks nothing under `.tickets/`, the committed
backend cannot work (`git add` refuses an ignored path), so the default mode
resolves to `local`: ticket files stay on disk in the main checkout, nothing about
them is committed, and no hook asks for them to be."""
from __future__ import annotations

import io
import json
import subprocess
from pathlib import Path

import pytest
from hook_support import load_hook

from lib import settings, storage, ticket, worktrees
from lib.storage import digest, mode
from lib.storage.base import StorageConfigError

pytestmark = pytest.mark.usefixtures("reviewed")

guard = load_hook("ticket_commit_guard", "ignored")


def git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), *args], capture_output=True, text=True, check=True
    ).stdout.strip()


def make_repo(top: Path, *, ignore_tickets: bool = True, nested: bool = False) -> Path:
    """A repo with a bare origin and no `.harness.toml`; returns the project dir."""
    top.mkdir(parents=True)
    subprocess.run(["git", "init", "-q", "-b", "main", str(top)], check=True)
    git(top, "config", "user.email", "dev@x.c")
    git(top, "config", "user.name", "dev")
    project = top / "app" if nested else top
    project.mkdir(parents=True, exist_ok=True)
    (project / "app.py").write_text("value = 0\n", encoding="utf-8")
    ignores = ".worktrees/\n.harness/\n" + (".tickets/\n" if ignore_tickets else "")
    (top / ".gitignore").write_text(ignores, encoding="utf-8")
    (project / ".tickets").mkdir()
    (project / ".tickets" / "_standards.md").write_text("# standards\n", encoding="utf-8")
    git(top, "add", "-A")
    git(top, "commit", "-qm", "seed")
    bare = top.parent / f"{top.name}-origin.git"
    subprocess.run(["git", "init", "--bare", "-q", "-b", "main", str(bare)], check=True)
    git(top, "remote", "add", "origin", str(bare))
    git(top, "push", "-q", "-u", "origin", "main")
    return project


def claim_and_design(project: Path, name: str = "widget") -> tuple[str, Path]:
    slug = ticket.claim(project, name, name.title(), push=True)
    directory = storage.get_backend(project).ticket_dir(project, slug)
    assert directory is not None
    for document in digest.DOCUMENTS:
        (directory / document).write_text(f"# {document}\n", encoding="utf-8")
    return slug, directory


def run_guard(project: Path, monkeypatch: pytest.MonkeyPatch, capsys) -> tuple[int, str]:
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps({"cwd": str(project)})))
    code = guard.main()
    return code, capsys.readouterr().err


@pytest.fixture(params=[False, True], ids=["flat", "nested"])
def project(request: pytest.FixtureRequest, tmp_path: Path) -> Path:
    return make_repo(tmp_path / "repo", nested=request.param)


# ── detection ────────────────────────────────────────────────────────────────

def test_effective_mode_is_a_pure_choice() -> None:
    default = settings.TicketSettings()
    pinned = settings.TicketSettings(storage="committed", epoch="2")
    github = settings.TicketSettings(storage="github", host="github.com", repo="o/r")
    assert mode.effective_mode(default, None, tickets_ignored=True) == "local"
    assert mode.effective_mode(default, None, tickets_ignored=False) == "committed"
    assert mode.effective_mode(default, "local", tickets_ignored=False) == "local"
    assert mode.effective_mode(pinned, None, tickets_ignored=True) == "committed"
    assert mode.effective_mode(github, None, tickets_ignored=True) == "github"


def test_an_ignored_tickets_folder_selects_local(project: Path) -> None:
    assert mode.tickets_ignored(project.resolve())
    assert storage.get_backend(project).name == "local"


def test_a_tracked_tickets_folder_stays_committed(tmp_path: Path) -> None:
    project = make_repo(tmp_path / "repo", ignore_tickets=False)
    assert not mode.tickets_ignored(project.resolve())
    assert storage.get_backend(project).name == "committed"


def test_a_tracked_file_under_an_ignored_folder_is_not_detected(tmp_path: Path) -> None:
    project = make_repo(tmp_path / "repo")
    git(project, "add", "-f", ".tickets/_standards.md")
    git(project, "commit", "-qm", "force-track standards")
    assert not mode.tickets_ignored(project.resolve())
    assert storage.get_backend(project).name == "committed"


def test_old_ignored_archives_and_shared_claims_do_not_block(tmp_path: Path) -> None:
    """A repository that stopped tracking its tickets keeps the old files on disk
    and the old claims on the ledger; neither is a committed ticket any more."""
    project = make_repo(tmp_path / "repo", ignore_tickets=False)
    ticket.claim(project, "old", "Old", push=True)  # a shared, committed-mode claim
    archived = project / ".tickets" / "completed" / "0001-old"
    archived.mkdir(parents=True)
    (archived / "status.md").write_text("status: done\n", encoding="utf-8")
    (project / ".gitignore").write_text(".worktrees/\n.harness/\n.tickets/\n", encoding="utf-8")
    git(project, "rm", "-r", "-q", "--cached", ".tickets")
    git(project, "commit", "-qam", "stop tracking tickets")
    assert storage.get_backend(project).name == "local"
    assert ticket.claim(project, "new", "New", push=True) == "0002-new"


def test_removing_the_ignore_after_use_fails_closed(project: Path) -> None:
    claim_and_design(project)
    gitignore = project.resolve()
    while not (gitignore / ".gitignore").exists():
        gitignore = gitignore.parent
    (gitignore / ".gitignore").write_text(".worktrees/\n.harness/\n", encoding="utf-8")
    with pytest.raises(StorageConfigError, match="last used `local`"):
        storage.get_backend(project)


# ── the lifecycle leaves git clean and the files on disk ─────────────────────

def test_claim_transition_and_delivery_leave_git_clean(project: Path) -> None:
    slug, directory = claim_and_design(project)
    main = project.resolve()
    assert directory == main / ".tickets" / "local" / slug
    assert git(project, "status", "--porcelain") == ""

    code = worktrees.project_dir(project, f"ticket/{slug}")
    assert code is not None and not (code / ".tickets").exists()
    backend = storage.get_backend(code)
    assert backend.name == "local"
    assert backend.ticket_dir(code, slug) == directory

    backend.approve(project, slug)
    (code / "feature.py").write_text("feature = 1\n", encoding="utf-8")
    git(code, "add", "feature.py")
    git(code, "commit", "-qm", "feat: feature")
    backend.set_status(project, slug, "review-ready", push=True)
    assert ticket.list_tickets(project)[0]["status"] == "review-ready"
    assert git(project, "status", "--porcelain") == ""
    assert git(code, "status", "--porcelain") == ""

    ticket.deliver_squash(project, f"ticket/{slug}", slug, "Widget")
    archived = main / ".tickets" / "local" / "completed" / slug
    assert "status: done" in (archived / "status.md").read_text(encoding="utf-8")
    assert (archived / "solution.md").is_file()
    assert (main / ".tickets" / "_standards.md").is_file()
    assert (main / "feature.py").is_file()
    assert git(project, "status", "--porcelain") == ""
    delivered = git(project, "show", "--name-only", "--format=", "HEAD")
    assert ".tickets" not in delivered and "feature.py" in delivered


# ── the Stop guard ───────────────────────────────────────────────────────────

def test_the_stop_guard_ignores_local_ticket_files(
    project: Path, monkeypatch: pytest.MonkeyPatch, capsys,
) -> None:
    _slug, directory = claim_and_design(project)
    (directory / "problem.md").write_text("edited\n", encoding="utf-8")
    assert run_guard(project, monkeypatch, capsys)[0] == 0


def test_the_stop_guard_still_blocks_in_tracked_mode(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys,
) -> None:
    project = make_repo(tmp_path / "repo", ignore_tickets=False)
    _slug, directory = claim_and_design(project)
    (directory / "problem.md").write_text("edited\n", encoding="utf-8")
    code, err = run_guard(project, monkeypatch, capsys)
    assert code == 2 and "problem.md" in err
