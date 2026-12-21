"""Ticket 0086: configurable worktree location."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from lib import gitio, settings, ticket, worktrees

pytestmark = pytest.mark.usefixtures("reviewed")


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), *args], capture_output=True, text=True, check=True
    ).stdout.strip()


def _init(top: Path, offset: str = "") -> Path:
    top.mkdir(parents=True, exist_ok=True)
    _git(top, "init", "-q", "-b", "main")
    _git(top, "config", "user.email", "dev@example.com")
    _git(top, "config", "user.name", "Dev")
    _git(top, "config", "commit.gpgsign", "false")
    project = top / offset if offset else top
    (project / ".tickets").mkdir(parents=True, exist_ok=True)
    (project / ".tickets" / ".keep").write_text("", encoding="utf-8")
    _git(top, "add", "-A")
    _git(top, "commit", "-qm", "seed")
    return project


def _setting(project: Path, value: str, local: bool = False) -> None:
    path = project / (".harness/local.toml" if local else ".harness.toml")
    path.parent.mkdir(exist_ok=True)
    path.write_text(f"[worktrees]\ndir = {json.dumps(value)}\n", encoding="utf-8")


def _ledger(project: Path) -> list[dict]:
    # Read below the storage layer: a malformed settings file now blocks it too
    # (ticket 0088 NFR-1), and this helper must see the ledger regardless.
    return gitio.ledger_read(project)


# ── FR-1 settings ──────────────────────────────────────────────────────────

def test_local_override_wins_per_key(tmp_path: Path) -> None:
    project = _init(tmp_path / "r")
    _setting(project, ".team")
    assert settings.load_worktree_dir(project) == ".team"
    _setting(project, ".mine", local=True)
    assert settings.load_worktree_dir(project) == ".mine"
    assert settings.load_worktree_dir(project, use_local=False) == ".team"


@pytest.mark.parametrize("offset", ["", "proj"])
def test_settings_read_from_main_checkout_inside_worktree(tmp_path: Path, offset: str) -> None:
    project = _init(tmp_path / "r", offset)
    slug = ticket.claim(project, "widget", "Widget")
    _setting(project, ".custom")  # uncommitted: only the main checkout has it
    checkout = worktrees.find(project, f"ticket/{slug}")
    assert checkout is not None
    inside = checkout / offset if offset else checkout
    assert worktrees.main_project_dir(inside) == project.resolve()
    assert worktrees.worktree_root(inside) == project.resolve() / ".custom"


# ── FR-2..4 detection ──────────────────────────────────────────────────────

def test_default_is_dot_worktrees(tmp_path: Path) -> None:
    project = _init(tmp_path / "r")
    assert worktrees.worktree_root(project) == project.resolve() / ".worktrees"


def test_existing_single_parent_is_reused(tmp_path: Path) -> None:
    project = _init(tmp_path / "r")
    _git(project, "worktree", "add", "-q", ".claude/worktrees/0001-a", "-b", "ticket/0001-a")
    assert worktrees.worktree_root(project) == project.resolve() / ".claude" / "worktrees"


def test_two_parents_fall_through_to_default(tmp_path: Path) -> None:
    project = _init(tmp_path / "r")
    _git(project, "worktree", "add", "-q", ".a/0001-a", "-b", "ticket/0001-a")
    _git(project, "worktree", "add", "-q", ".b/0002-b", "-b", "ticket/0002-b")
    assert worktrees.worktree_root(project) == project.resolve() / ".worktrees"


def test_non_harness_branches_are_not_detected(tmp_path: Path) -> None:
    project = _init(tmp_path / "r")
    _git(project, "worktree", "add", "-q", ".claude/worktrees/x", "-b", "feature/x")
    assert worktrees.worktree_root(project) == project.resolve() / ".worktrees"


def test_junk_and_empty_leftovers_are_not_collisions(tmp_path: Path) -> None:
    project = _init(tmp_path / "r")
    (project / ".worktrees" / "leftover").mkdir(parents=True)
    (project / ".worktrees" / ".DS_Store").write_text("x", encoding="utf-8")
    assert worktrees.worktree_root(project) == project.resolve() / ".worktrees"


@pytest.mark.parametrize("kind", ["file", "tracked", "foreign"])
def test_collisions_move_to_harness_worktrees(tmp_path: Path, kind: str) -> None:
    project = _init(tmp_path / "r")
    target = project / ".worktrees"
    if kind == "file":
        target.write_text("x", encoding="utf-8")
    elif kind == "tracked":
        target.mkdir()
        (target / "f").write_text("x", encoding="utf-8")
        _git(project, "add", "-f", ".worktrees/f")
    else:
        _init(target / "other")
    assert worktrees.worktree_root(project) == project.resolve() / ".harness-worktrees"


def test_both_candidates_colliding_fails(tmp_path: Path) -> None:
    project = _init(tmp_path / "r")
    (project / ".worktrees").write_text("x", encoding="utf-8")
    (project / ".harness-worktrees").write_text("x", encoding="utf-8")
    with pytest.raises(worktrees.WorktreeError):
        worktrees.worktree_root(project)


# ── FR-5 validation ────────────────────────────────────────────────────────

@pytest.mark.parametrize(
    "bad",
    [
        "../outside", "/abs/.x", "visible", ".a/../b", ".a/b c", ".a\nb", ".a*",
        ".git", ".GIT/x", ".Tickets", ".a/.harness", "", ".",
    ],
)
def test_invalid_roots_are_rejected(tmp_path: Path, bad: str) -> None:
    project = _init(tmp_path / "r")
    with pytest.raises(worktrees.WorktreeError):
        worktrees.validate_root(project, bad)


def test_symlinked_roots_are_checked_in_resolved_form(tmp_path: Path) -> None:
    project = _init(tmp_path / "r")
    (project / ".sneaky").symlink_to(project / ".tickets")
    (project / ".worktrees").symlink_to(tmp_path)
    for bad in (".sneaky", ".worktrees"):
        with pytest.raises(worktrees.WorktreeError, match="symlink"):
            worktrees.validate_root(project, bad)
    with pytest.raises(worktrees.WorktreeError, match="symlink"):
        worktrees.worktree_root(project)


def test_file_and_tracked_dir_rejected(tmp_path: Path) -> None:
    project = _init(tmp_path / "r")
    (project / ".afile").write_text("x", encoding="utf-8")
    (project / ".tracked").mkdir()
    (project / ".tracked" / "f").write_text("x", encoding="utf-8")
    _git(project, "add", "-f", ".tracked/f")
    for bad in (".afile", ".tracked"):
        with pytest.raises(worktrees.WorktreeError):
            worktrees.validate_root(project, bad)


# ── FR-6 lookup ────────────────────────────────────────────────────────────

def test_find_ignores_foreign_outside_and_prunable(tmp_path: Path) -> None:
    project = _init(tmp_path / "r")
    _git(project, "worktree", "add", "-q", str(tmp_path / "outside"), "-b", "ticket/0001-a")
    assert worktrees.find(project, "ticket/0001-a") is None
    _git(project, "worktree", "add", "-q", ".w/0002-b", "-b", "ticket/0002-b")
    assert worktrees.find(project, "ticket/0002-b") == project.resolve() / ".w" / "0002-b"
    subprocess.run(["rm", "-rf", str(project / ".w")], check=True)
    assert worktrees.find(project, "ticket/0002-b") is None
    assert worktrees.find(project, "main") is None


def test_find_matches_detached_checkout_by_dir_name(tmp_path: Path) -> None:
    project = _init(tmp_path / "r")
    _git(project, "worktree", "add", "-q", ".w/batch-0001-a", "-b", "batch/0001-a")
    _git(project / ".w" / "batch-0001-a", "checkout", "-q", "--detach")
    assert worktrees.find(project, "batch/0001-a") is not None


def test_cli_miss_has_its_own_exit_code(tmp_path: Path, monkeypatch, capsys) -> None:
    project = _init(tmp_path / "r")
    monkeypatch.chdir(project)
    assert ticket._main(["worktree", "path", "0001-nothing"]) == worktrees.EXIT_MISS
    assert capsys.readouterr().out == ""
    assert ticket._main(["worktree", "bogus"]) == 2


@pytest.mark.parametrize("offset", ["", "proj"])
def test_cli_checkout_root_and_project_dir(tmp_path: Path, monkeypatch, capsys, offset) -> None:
    project = _init(tmp_path / "r", offset)
    monkeypatch.chdir(project)
    assert ticket._main(["worktree", "create", "batch/0001-a", "--base", "main"]) == 0
    capsys.readouterr()
    assert ticket._main(["worktree", "path", "batch/0001-a"]) == 0
    checkout = Path(capsys.readouterr().out.strip())
    assert checkout.name == "batch-0001-a"
    assert ticket._main(["worktree", "project-dir", "batch/0001-a"]) == 0
    inner = Path(capsys.readouterr().out.strip())
    assert inner == (checkout / offset if offset else checkout)


# ── FR-7 create / reopen ───────────────────────────────────────────────────

def test_create_returns_existing_and_attaches_local_branch(tmp_path: Path) -> None:
    project = _init(tmp_path / "r")
    first = worktrees.create(project, "ticket/0001-a", "main")
    assert worktrees.create(project, "ticket/0001-a", "main") == first
    _git(project, "worktree", "remove", "--force", str(first))
    _git(first.parent.parent, "branch", "--list", "ticket/0001-a")
    again = worktrees.create(project, "ticket/0001-a", "main")
    assert _git(again, "rev-parse", "--abbrev-ref", "HEAD") == "ticket/0001-a"


def test_create_writes_exclude_anchored_at_toplevel(tmp_path: Path) -> None:
    project = _init(tmp_path / "r", "proj")
    _setting(project, ".custom/wt")
    worktrees.create(project, "ticket/0001-a", "main")
    exclude = (project.parent / ".git" / "info" / "exclude").read_text(encoding="utf-8")
    assert "/proj/.custom/wt/" in exclude.splitlines()
    assert ".custom" not in _git(project, "status", "--porcelain")


def test_create_fails_when_git_fails(tmp_path: Path) -> None:
    project = _init(tmp_path / "r")
    (project / ".worktrees" / "0001-a").mkdir(parents=True)
    (project / ".worktrees" / "0001-a" / "junk").write_text("x", encoding="utf-8")
    with pytest.raises(worktrees.WorktreeError):
        worktrees.create(project, "ticket/0001-a", "main")


def _with_remote(tmp_path: Path) -> Path:
    origin = tmp_path / "origin.git"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(origin)], check=True)
    project = _init(tmp_path / "r")
    _git(project, "remote", "add", "origin", str(origin))
    _git(project, "push", "-q", "-u", "origin", "main")
    return project


def test_resume_tracks_origin_branch(tmp_path: Path) -> None:
    project = _with_remote(tmp_path)
    _git(project, "push", "-q", "origin", "main:refs/heads/ticket/0001-a")
    _git(project, "fetch", "-q")
    checkout = worktrees.create(project, "ticket/0001-a", "main", resume=True)
    assert _git(checkout, "rev-parse", "--abbrev-ref", "@{u}") == "origin/ticket/0001-a"


def test_reopen_delivered_starts_from_main_and_replaces_stale_remote(tmp_path: Path) -> None:
    project = _with_remote(tmp_path)
    slug = ticket.claim(project, "widget", "Widget", push=True)
    branch = f"ticket/{slug}"
    checkout = worktrees.find(project, branch)
    assert checkout is not None
    (checkout / "feature.txt").write_text("x", encoding="utf-8")
    _git(checkout, "add", "-A")
    _git(checkout, "commit", "-qm", "feat: x")
    _git(checkout, "push", "-q")
    ticket.deliver_squash(project, branch, slug, "Widget")
    assert worktrees.find(project, branch) is None
    ticket.reopen(project, slug, push=True)
    reopened = worktrees.find(project, branch)
    assert reopened is not None
    assert _git(reopened, "merge-base", "--is-ancestor", "main", "HEAD") == ""
    assert _git(project, "rev-parse", f"origin/{branch}") == _git(reopened, "rev-parse", "HEAD")


def test_reopen_refuses_existing_local_branch(tmp_path: Path) -> None:
    project = _init(tmp_path / "r")
    slug = ticket.claim(project, "widget", "Widget")
    with pytest.raises(RuntimeError, match="already exists"):
        ticket.reopen(project, slug, push=False)


# ── FR-8 / NFR-2 ───────────────────────────────────────────────────────────

@pytest.mark.parametrize("content", ['[worktrees]\ndir = "../outside"\n', "[worktrees\n"])
def test_bad_setting_leaves_ledger_unchanged(tmp_path: Path, content: str) -> None:
    project = _init(tmp_path / "r")
    (project / ".harness.toml").write_text(content, encoding="utf-8")
    with pytest.raises((worktrees.WorktreeError, settings.SettingsError)):
        ticket.claim(project, "widget", "Widget")
    assert _ledger(project) == []
    assert not (tmp_path / "outside").exists()


def test_malformed_file_message_names_path(tmp_path: Path) -> None:
    project = _init(tmp_path / "r")
    (project / ".harness.toml").write_text("[worktrees\n", encoding="utf-8")
    with pytest.raises(settings.SettingsError, match=r"\.harness\.toml"):
        settings.load_worktree_dir(project)


# ── NFR-3 end to end with a custom root ────────────────────────────────────

def test_custom_root_lifecycle_and_lookup_after_setting_change(tmp_path: Path) -> None:
    project = _init(tmp_path / "r")
    _setting(project, ".claude/worktrees")
    slug = ticket.claim(project, "widget", "Widget")
    checkout = project.resolve() / ".claude" / "worktrees" / slug
    assert checkout.is_dir()
    _setting(project, ".other")
    listed = ticket.list_tickets(project)
    assert listed[0]["status"] == "claimed" and listed[0]["owner"] == "dev@example.com"
    ticket.cancel(project, slug, push=False)
    assert not checkout.exists()
    assert _git(project, "branch", "--list", f"ticket/{slug}") == ""


def test_cancel_with_missing_worktree_still_deletes_branch(tmp_path: Path) -> None:
    project = _init(tmp_path / "r")
    slug = ticket.claim(project, "widget", "Widget")
    subprocess.run(["rm", "-rf", str(project / ".worktrees" / slug)], check=True)
    ticket.cancel(project, slug, push=False)
    assert _git(project, "branch", "--list", f"ticket/{slug}") == ""
    assert slug not in _git(project, "worktree", "list")


# ── FR-11 scanner exclusions ───────────────────────────────────────────────

def test_exclusions_are_only_strictly_inside_the_target(tmp_path: Path) -> None:
    project = _init(tmp_path / "r")
    checkout = worktrees.create(project, "ticket/0001-a", "main")
    assert project.resolve() / ".worktrees" in worktrees.scan_exclusions(project)
    assert worktrees.scan_exclusions(checkout) == []
    _setting(project, ".newroot")
    skipped = worktrees.scan_exclusions(project)
    assert {project.resolve() / ".worktrees", project.resolve() / ".newroot"} <= set(skipped)


def test_exclusions_empty_when_resolution_fails(tmp_path: Path) -> None:
    assert worktrees.scan_exclusions(tmp_path) == []


# ── FR-12 writer ───────────────────────────────────────────────────────────

def test_writer_preserves_other_tables_and_is_idempotent(tmp_path: Path) -> None:
    path = tmp_path / ".harness.toml"
    path.write_text('# keep\n[gates]\ntimeout = 5\n\n[worktrees]\ndir = ".a"\n\n[x]\ny = 1\n',
                    encoding="utf-8")
    assert settings.write_worktree_dir(tmp_path, ".b") is True
    text = path.read_text(encoding="utf-8")
    assert "# keep" in text and "[x]" in text and 'dir = ".b"' in text and '".a"' not in text
    before = path.stat().st_mtime_ns
    assert settings.write_worktree_dir(tmp_path, ".b") is False
    assert path.stat().st_mtime_ns == before


def test_writer_leaves_file_untouched_when_candidate_is_invalid(tmp_path: Path) -> None:
    path = tmp_path / ".harness.toml"
    original = 'worktrees = { dir = ".a" }\n'
    path.write_text(original, encoding="utf-8")
    with pytest.raises(settings.SettingsError):
        settings.write_worktree_dir(tmp_path, ".b")
    assert path.read_text(encoding="utf-8") == original


def test_writer_creates_file(tmp_path: Path) -> None:
    settings.write_worktree_dir(tmp_path, ".worktrees")
    assert settings.load_worktree_dir(tmp_path) == ".worktrees"


# ── FR-11 scanner command lines ────────────────────────────────────────────

def _project_with_worktree(tmp_path: Path) -> tuple[Path, Path]:
    project = _init(tmp_path / "r")
    checkout = worktrees.create(project, "ticket/0001-a", "main")
    return project, checkout


def test_ruff_skips_worktree_root_from_project_dir_only(tmp_path: Path) -> None:
    from gates import python as py_gate

    project, checkout = _project_with_worktree(tmp_path)
    argv = py_gate._ruff_dir_argv(project)
    assert argv[argv.index("--extend-exclude") + 1] == ".worktrees"
    assert "--extend-exclude" not in py_gate._ruff_dir_argv(checkout)


def test_planted_finding_reported_in_worktree_and_skipped_from_project(tmp_path: Path) -> None:
    from gates import python as py_gate

    project, checkout = _project_with_worktree(tmp_path)
    (project / ".git" / "info" / "exclude").write_text("", encoding="utf-8")
    (checkout / "bad.py").write_text("import os\n", encoding="utf-8")  # F401
    assert py_gate._lint_gate_dir(str(checkout)).passed is False
    assert py_gate._lint_gate_dir(str(project)).passed is True


def test_bandit_commands_exclude_worktree_root(tmp_path: Path) -> None:
    from gates import python as py_gate
    from gates import sast_bandit

    project, checkout = _project_with_worktree(tmp_path)
    cmd = sast_bandit._bandit_command(project.resolve(), None)
    assert f"{project.resolve() / '.worktrees'}/" in cmd[cmd.index("--exclude") + 1].split(",")
    assert "./.worktrees/" in py_gate._bandit_dir_excludes(project).split(",")
    assert ".worktrees" not in py_gate._bandit_dir_excludes(checkout)
    (checkout / "a.py").write_text("x = 1\n", encoding="utf-8")
    assert sast_bandit._has_python_files(project) is False
    assert sast_bandit._has_python_files(checkout) is True


# ── NFR-1 ──────────────────────────────────────────────────────────────────

def test_new_modules_import_only_stdlib_and_tomli() -> None:
    import ast
    import sys

    root = Path(__file__).resolve().parent.parent / "lib"
    for name in ("settings.py", "worktrees.py"):
        for node in ast.walk(ast.parse((root / name).read_text(encoding="utf-8"))):
            if isinstance(node, ast.Import):
                modules = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom):
                modules = [node.module or ""]
            else:
                continue
            for module in modules:
                top = module.split(".")[0]
                assert top in sys.stdlib_module_names | {"lib", "tomli", "tomllib"}, (name, module)


# ── watcher and stop hook locate tickets through git ───────────────────────

def test_watcher_finds_ticket_under_custom_root(tmp_path: Path) -> None:
    from lib import autopilot_watch

    project = _init(tmp_path / "r")
    _setting(project, ".custom")
    slug = ticket.claim(project, "widget", "Widget")
    found = autopilot_watch.scan_worktree_tickets(project)
    assert [info.worktree_dir for info in found] == [project.resolve() / ".custom" / slug]


def test_stop_hook_finds_ticket_under_custom_root(tmp_path: Path) -> None:
    import importlib.util
    import sys

    hook_path = Path(__file__).resolve().parent.parent / "hooks" / "stop_full_gate.py"
    spec = importlib.util.spec_from_file_location("stop_full_gate_0086", hook_path)
    assert spec is not None and spec.loader is not None
    hook = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = hook
    spec.loader.exec_module(hook)

    project = _init(tmp_path / "r")
    _setting(project, ".custom")
    checkout = worktrees.create(project, "ticket/0001-a", "main")
    # The status is read where the backend keeps it: in the worktree (ticket 0099).
    ticket_dir = checkout / ".tickets" / "0001-a"
    ticket_dir.mkdir(parents=True)
    (ticket_dir / "status.md").write_text("status: review-ready\n", encoding="utf-8")
    assert [c.worktree_dir for c in hook.discover_tickets_to_gate(project)] == [checkout.resolve()]


# ── FR-9/10 content ────────────────────────────────────────────────────────

_ROOT = Path(__file__).resolve().parent.parent
_DOCS = sorted(
    path for top in ("commands", "context", "skills", "agents") for path in (_ROOT / top).rglob("*.md")
)


def test_no_hardcoded_worktree_root_or_shell_variable() -> None:
    sources = [
        *(_ROOT / "lib").rglob("*.py"), *(_ROOT / "hooks").rglob("*.py"),
        *(_ROOT / "gates").rglob("*.py"), *(_ROOT / "skills").rglob("*.py"), *_DOCS,
    ]
    offenders = []
    for path in sources:
        if path.name == "worktrees.py":
            continue
        text = path.read_text(encoding="utf-8")
        for needle in (".worktrees/", '".worktrees"', "$worktree", "$WT"):
            if needle in text:
                offenders.append(f"{path.relative_to(_ROOT)}: {needle}")
    assert offenders == []


def test_documents_using_placeholders_point_to_the_resolve_step() -> None:
    for path in _DOCS:
        text = path.read_text(encoding="utf-8")
        if "<worktree>" in text or "<project>/" in text:
            assert "Resolve the worktree" in text, path


def test_resolve_step_states_the_failure_rules() -> None:
    text = (_ROOT / "context" / "harness-reference.md").read_text(encoding="utf-8")
    section = text.split("### Resolve the worktree", 1)[1].split("\n### ", 1)[0]
    for needle in ("worktree path", "worktree project-dir", "exit code 3", "stops", "never shell variables"):
        assert needle in section


def test_init_shows_and_persists_the_root() -> None:
    text = (_ROOT / "commands" / "init.md").read_text(encoding="utf-8")
    assert "worktree root --no-local" in text and "worktree persist" in text


# ── critic round 1 ─────────────────────────────────────────────────────────

def test_symlink_to_a_tracked_directory_is_rejected(tmp_path: Path) -> None:
    project = _init(tmp_path / "r")
    (project / ".github").mkdir()
    (project / ".github" / "f").write_text("x", encoding="utf-8")
    _git(project, "add", "-f", ".github/f")
    (project / ".link").symlink_to(project / ".github")
    with pytest.raises(worktrees.WorktreeError, match="tracked"):
        worktrees.validate_root(project, ".link")


def test_foreign_worktree_does_not_hide_its_parent_from_scanners(tmp_path: Path) -> None:
    project = _init(tmp_path / "r")
    _git(project, "worktree", "add", "-q", "src/scratch", "-b", "feature/x")
    (project / "src" / "real.py").write_text("x = 1\n", encoding="utf-8")
    skipped = worktrees.scan_exclusions(project)
    assert project.resolve() / "src" not in skipped
    assert project.resolve() / "src" / "scratch" in skipped


def test_rejected_reopen_push_reopens_nothing(tmp_path: Path) -> None:
    project = _with_remote(tmp_path)
    slug = ticket.claim(project, "widget", "Widget", push=True)
    ticket.cancel(project, slug, push=True)
    hook = tmp_path / "origin.git" / "hooks" / "pre-receive"
    hook.write_text(
        "#!/bin/sh\nwhile read old new ref; do\n"
        '  case "$ref" in refs/heads/ticket/*) exit 1;; esac\ndone\n',
        encoding="utf-8",
    )
    hook.chmod(0o755)
    with pytest.raises(RuntimeError, match="rejected"):
        ticket.reopen(project, slug, push=True)
    assert _git(project, "branch", "--list", f"ticket/{slug}") == ""
    assert worktrees.find(project, f"ticket/{slug}") is None
    assert [e for e in _ledger(project) if e.get("event") == "reopened"] == []


def test_list_tickets_with_missing_worktree_falls_back_to_claimed(tmp_path: Path) -> None:
    project = _init(tmp_path / "r")
    slug = ticket.claim(project, "widget", "Widget")
    subprocess.run(["rm", "-rf", str(project / ".worktrees" / slug)], check=True)
    assert ticket.list_tickets(project)[0]["status"] == "claimed"


def test_deliver_with_missing_worktree_still_deletes_branch(tmp_path: Path) -> None:
    project = _init(tmp_path / "r")
    slug = ticket.claim(project, "widget", "Widget")
    checkout = project / ".worktrees" / slug
    (checkout / "feature.txt").write_text("x", encoding="utf-8")
    _git(checkout, "add", "-A")
    _git(checkout, "commit", "-qm", "feat: x")
    subprocess.run(["rm", "-rf", str(checkout)], check=True)
    ticket.deliver_squash(project, f"ticket/{slug}", slug, "Widget")
    assert _git(project, "branch", "--list", f"ticket/{slug}") == ""
    assert (project / "feature.txt").exists()


# ── monorepo-sensitive document instructions ───────────────────────────────

def test_documents_use_the_project_dir_where_tickets_live() -> None:
    build = (_ROOT / "context/flows/build-ticket.md").read_text(encoding="utf-8")
    # Ticket 0098: the flow no longer reads _standards.md itself; it gates <project>.
    assert 'gate_run_on_dir("<project>", "auto", project_root)' in build
    assert "set-status XXXX implementing --push   # cwd = <project>" in build
    assert "worktree_dir /" not in build and "worktree_dir/" not in build
    batch = (_ROOT / "context/flows/autopilot-batch.md").read_text(encoding="utf-8")
    assert "run from that member's project dir" in batch
    gate = (_ROOT / "commands/gate.md").read_text(encoding="utf-8")
    assert 'Path("<ticket-dir>") / "gate-findings.md"' in gate


def test_deliver_rebase_step_resolves_each_other_ticket() -> None:
    text = (_ROOT / "context/flows/deliver-ticket.md").read_text(encoding="utf-8")
    step = text.split("## Step 7 — Rebase in-flight worktrees", 1)[1].split("\n## ", 1)[0]
    assert "worktree path YYYY-<slug>" in step and "exit code 3" in step
    assert "<worktree>" not in step and "<project>" not in step
