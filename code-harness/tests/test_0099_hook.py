"""Ticket 0099 — the Stop hook checks gate stamps for every review-ready ticket
(FR-3 to FR-8, NFR-1, NFR-3). Tickets are claimed through the real CLI path in
temp repos, in `committed` and `github` (stubbed `gh`) storage."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest
from gh_support import claim, git, install, make_github, make_repo

from lib import gate_stamp, ticket, worktrees

ROOT = Path(__file__).resolve().parent.parent
HOOK = ROOT / "hooks" / "stop_full_gate.py"


@pytest.fixture
def git_only_path(tmp_path: Path) -> str:
    """A PATH holding git (and the fake gh when installed) but no gate tool."""
    bin_dir = tmp_path / "git-only"
    bin_dir.mkdir()
    real = subprocess.run(["which", "git"], capture_output=True, text=True, check=True).stdout.strip()
    (bin_dir / "git").symlink_to(real)
    return str(bin_dir)


@pytest.fixture(params=["committed", "github"])
def project(request, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    if request.param == "github":
        install(tmp_path, monkeypatch)
        return make_github(tmp_path / "repo", nested=True)
    return make_repo(tmp_path / "repo", nested=True)


def run_hook(cwd: Path, path: str, session: str | None = None) -> tuple[int, str]:
    payload: dict[str, str] = {"cwd": str(cwd)}
    if session is not None:
        payload["session_id"] = session
    extra = os.environ.get("PATH", "").split(os.pathsep)
    fake_gh = [p for p in extra if p.endswith("fake-bin")]
    env = {**os.environ, "PATH": os.pathsep.join([path, *fake_gh])}
    proc = subprocess.run(
        [sys.executable, str(HOOK)], input=json.dumps(payload), capture_output=True,
        text=True, env=env, timeout=60, check=False,
    )
    return proc.returncode, proc.stderr


def review_ready(project: Path, name: str = "widget") -> tuple[str, Path]:
    slug, _directory = claim(project, name)
    checkout = worktrees.find(project, f"ticket/{slug}")
    assert checkout is not None
    wt_project = checkout / worktrees.project_offset(project)
    ticket.set_status(wt_project, slug, "review-ready")
    return slug, wt_project


def stamp(project_dir: Path, main_project: Path, outcome: str = "promote") -> None:
    current = gate_stamp.digest(project_dir)
    assert gate_stamp.record(project_dir, main_project, current, outcome, []) is None


# ── FR-4 / FR-6: block without a stamp, pass with one, from every cwd ────────

def test_review_ready_blocks_until_stamped_then_an_edit_blocks_again(
    project: Path, git_only_path: str,
) -> None:
    slug, wt_project = review_ready(project)
    places = (project, project.parent, wt_project)
    for cwd in places:
        code, err = run_hook(cwd, git_only_path)
        assert code == 2, (cwd, err)
        assert slug in err and "no stamp" in err
        assert f'gate_run_on_dir("{wt_project}", "auto", "{project}")' in err
        assert "current digest: " in err and "stamped digest: none" in err
    stamp(wt_project, project)
    for cwd in places:
        assert run_hook(cwd, git_only_path) == (0, ""), cwd
    (wt_project / "feature.py").write_text("NEW = 1\n")
    code, err = run_hook(project, git_only_path)
    assert code == 2 and "stale digest" in err


def test_a_block_stamp_and_changed_grading_files_block(project: Path, git_only_path: str) -> None:
    _slug, wt_project = review_ready(project)
    stamp(wt_project, project, outcome="block")
    code, err = run_hook(project, git_only_path)
    assert code == 2 and "stamped outcome block" in err
    stamp(wt_project, project)
    (project / ".tickets" / "_standards.md").write_text("tighter\n")
    code, err = run_hook(project, git_only_path)
    assert code == 2 and "changed grading files" in err


def test_a_ticket_without_a_worktree_is_never_a_candidate(project: Path, git_only_path: str) -> None:
    slug, wt_project = review_ready(project)
    git(project, "worktree", "remove", "--force", str(wt_project.parent))
    assert run_hook(project, git_only_path) == (0, "")


def test_an_unreadable_status_blocks(tmp_path: Path, git_only_path: str) -> None:
    project = make_repo(tmp_path / "repo", nested=True)
    slug, wt_project = review_ready(project)
    status = wt_project / ".tickets" / slug / "status.md"
    status.unlink()
    status.mkdir()
    code, err = run_hook(project, git_only_path)
    assert code == 2 and "cannot read" in err


def _batch(project: Path, slugs: list[str], manifest: bool = True) -> Path:
    lead = slugs[0]
    checkout = worktrees.create(project, f"batch/{lead}", f"ticket/{lead}")
    batch_project = checkout / worktrees.project_offset(project)
    if manifest:
        (batch_project / ".harness").mkdir(exist_ok=True)
        (batch_project / ".harness" / "batch-members").write_text("\n".join(slugs) + "\n")
    return batch_project


def test_a_batch_is_gated_once_in_place_of_its_members(project: Path, git_only_path: str) -> None:
    slug, _wt = review_ready(project)
    batch_project = _batch(project, [slug])
    code, err = run_hook(project, git_only_path)
    assert code == 2
    assert f"--- batch-{slug} ---" in err and f"--- {slug} ---" not in err
    assert str(batch_project) in err
    stamp(batch_project, project)
    assert run_hook(project, git_only_path) == (0, "")


def test_a_batch_without_a_manifest_blocks(project: Path, git_only_path: str) -> None:
    slug, _wt = review_ready(project)
    batch_project = _batch(project, [slug], manifest=False)
    code, err = run_hook(project, git_only_path)
    assert code == 2 and str(batch_project / ".harness" / "batch-members") in err


# ── FR-5: the sentinel, read from the main project ─────────────────────────

def test_the_sentinel_narrows_from_the_main_project(project: Path, git_only_path: str) -> None:
    first, first_wt = review_ready(project, "alpha")
    second, _ = review_ready(project, "beta")
    active = project / ".tickets" / ".active"

    active.write_text(first + "\n")
    code, err = run_hook(first_wt, git_only_path)
    assert code == 2 and first in err and second not in err

    batch_project = _batch(project, [second])
    active.write_text(f"batch-{second}\n")
    code, err = run_hook(first_wt, git_only_path)
    assert code == 2 and f"batch-{second}" in err and f"--- {first} ---" not in err
    stamp(batch_project, project)
    assert run_hook(first_wt, git_only_path) == (0, "")

    active.write_text("0999-delivered-long-ago\n")
    code, err = run_hook(first_wt, git_only_path)
    assert code == 2 and "names no review-ready ticket" in err and f"--- {first} ---" in err

    active.write_text("garbage value\n")
    code, err = run_hook(first_wt, git_only_path)
    assert code == 2 and "ignoring .tickets/.active" in err and f"--- {first} ---" in err


# ── FR-7: suppressions still block ──────────────────────────────────────────

def test_a_bare_noqa_blocks_despite_a_passing_stamp(project: Path, git_only_path: str) -> None:
    _slug, wt_project = review_ready(project)
    (wt_project / "mod.py").write_text("import os  # noqa\n")
    git(wt_project, "add", "mod.py")
    git(wt_project, "commit", "-qm", "suppress")
    stamp(wt_project, project)
    code, err = run_hook(project, git_only_path)
    assert code == 2 and "repair-integrity" in err and "no passing gate stamp" not in err


# ── FR-8: release ───────────────────────────────────────────────────────────

def test_a_repeated_block_is_released_and_an_edit_blocks_again(
    project: Path, git_only_path: str,
) -> None:
    _slug, wt_project = review_ready(project)
    assert run_hook(project, git_only_path, "s1")[0] == 2
    code, err = run_hook(project, git_only_path, "s1")
    assert code == 0 and "notice" in err and "no stamp" in err
    (wt_project / "feature.py").write_text("NEW = 1\n")
    assert run_hook(project, git_only_path, "s1")[0] == 2
    assert run_hook(project, git_only_path, "s1")[0] == 0
    stamp(wt_project, project)
    assert run_hook(project, git_only_path, "s1") == (0, "")
    (wt_project / "feature.py").write_text("NEW = 2\n")
    assert run_hook(project, git_only_path, "s1")[0] == 2
    assert run_hook(project, git_only_path)[0] == 2
    assert run_hook(project, git_only_path)[0] == 2


# ── FR-3: discovery without git ─────────────────────────────────────────────

def test_the_project_is_found_from_nested_places(tmp_path: Path, git_only_path: str) -> None:
    project = make_repo(tmp_path / "repo", nested=True)
    slug, wt_project = review_ready(project)
    sub = project / "pkg"
    sub.mkdir()
    for cwd in (project.parent, project, sub, wt_project.parent, wt_project):
        code, err = run_hook(cwd, git_only_path)
        assert code == 2 and slug in err, cwd


def test_a_non_harness_directory_runs_no_git(tmp_path: Path) -> None:
    plain = tmp_path / "plain"
    plain.mkdir()
    subprocess.run(["git", "init", "-q", str(plain)], check=True)
    log = tmp_path / "git-calls"
    bin_dir = tmp_path / "logging-git"
    bin_dir.mkdir()
    (bin_dir / "git").write_text(f'#!/bin/sh\necho "$@" >> "{log}"\nexit 1\n')
    (bin_dir / "git").chmod(0o755)
    assert run_hook(plain, str(bin_dir)) == (0, "")
    assert not log.exists()


# ── NFR-1 ───────────────────────────────────────────────────────────────────

def test_two_worktrees_check_in_under_ten_seconds(tmp_path: Path, git_only_path: str) -> None:
    project = make_repo(tmp_path / "repo", nested=True)
    for name in ("alpha", "beta"):
        _slug, wt_project = review_ready(project, name)
        stamp(wt_project, project)
    start = time.monotonic()
    assert run_hook(project, git_only_path) == (0, "")
    assert time.monotonic() - start < 10


def test_a_changed_suppression_set_or_error_text_blocks_after_a_release(
    project: Path, git_only_path: str,
) -> None:
    _slug, wt_project = review_ready(project)
    stamp(wt_project, project)
    (wt_project / "mod.py").write_text("import os  # noqa\n")
    git(wt_project, "add", "mod.py")
    git(wt_project, "commit", "-qm", "one")
    stamp(wt_project, project)
    assert run_hook(project, git_only_path, "s2")[0] == 2
    assert run_hook(project, git_only_path, "s2")[0] == 0
    (wt_project / "mod.py").write_text("import os  # noqa\nimport re  # noqa\n")
    git(wt_project, "add", "mod.py")
    git(wt_project, "commit", "-qm", "two")
    stamp(wt_project, project)
    code, err = run_hook(project, git_only_path, "s2")
    assert code == 2 and "pragma(s): 2" in err

    (project / ".harness.toml").write_text("[tickets\n")
    first = run_hook(project, git_only_path, "s2")
    assert first[0] == 2 and "cannot read tickets" in first[1]
    assert run_hook(project, git_only_path, "s2")[0] == 0
    (project / ".harness.toml").write_text("[tickets]\nstorage = 'nope'\n")
    assert run_hook(project, git_only_path, "s2")[0] == 2


def test_an_unexpected_error_blocks(tmp_path: Path, monkeypatch, capsys) -> None:
    import io

    from hook_support import load_hook

    hook = load_hook("stop_full_gate", "0099err")
    project = make_repo(tmp_path / "repo", nested=True)

    def explode(_project: Path) -> None:
        raise ValueError("surprise")

    monkeypatch.setattr(hook, "collect", explode)
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps({"cwd": str(project)})))
    assert hook.main() == 2
    assert "unexpected error: ValueError: surprise" in capsys.readouterr().err


def test_unreadable_hook_input_blocks(tmp_path: Path, monkeypatch, capsys) -> None:
    import io

    from hook_support import load_hook

    hook = load_hook("stop_full_gate", "0099input")

    class Broken(io.StringIO):
        def read(self, *_args: object) -> str:
            raise UnicodeDecodeError("utf-8", b"\xff", 0, 1, "invalid start byte")

    monkeypatch.setattr("sys.stdin", Broken())
    assert hook.main() == 2
    assert "cannot read the hook input: UnicodeDecodeError" in capsys.readouterr().err
