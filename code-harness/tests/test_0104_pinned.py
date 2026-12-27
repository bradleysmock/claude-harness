"""Ticket 0104 FR-6: the server, the Stop hook and the stamp helpers read a
worktree through the main checkout's record, never through its own ``.git``."""
from __future__ import annotations

import subprocess
from pathlib import Path

import pytest
from hook_support import load_hook
from repo_support import git, make_repo, worktree
from test_0099_server import _ok, _run, _suite

from lib import gate_stamp, server
from lib import test_harness_paths as thp
from lib import trusted_root as tr


def common_of(repo: Path) -> Path:
    return Path(git(repo, "rev-parse", "--path-format=absolute", "--git-common-dir"))


def redirect_to_clone(wt: Path, tmp_path: Path) -> Path:
    """Point ``wt``'s worktree ``.git`` at a clone's worktree on the same commit;
    return the clone's common dir."""
    root = Path(git(wt, "rev-parse", "--show-toplevel"))
    head = git(wt, "rev-parse", "HEAD")
    clone = tmp_path / "decoy"
    subprocess.run(["git", "clone", "-q", str(common_of(wt).parent), str(clone)], check=True)
    git(clone, "fetch", "-q", str(common_of(wt).parent), head)
    git(clone, "worktree", "add", "-q", "--detach", str(tmp_path / "decoy-wt"), head)
    decoy_common = common_of(clone)
    (root / ".git").write_text(f"gitdir: {decoy_common / 'worktrees' / 'decoy-wt'}\n")
    return decoy_common


@pytest.fixture
def app(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    project = make_repo(tmp_path / "repo")
    (project / "pyproject.toml").write_text("[project]\nname = 'app'\nversion = '0'\n")
    git(project.parent, "add", "-A")
    git(project.parent, "commit", "-qm", "pyproject")
    anchor = tr.anchor(project)
    monkeypatch.setattr(server, "_anchor", lambda: anchor)
    return project


def stamps_in(common: Path) -> list[Path]:
    return sorted((common / "harness" / "gate-stamps").glob("*.json"))


def test_the_server_stamps_through_the_record_not_a_decoy(
        app: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    wt = worktree(app)
    decoy_common = redirect_to_clone(wt, tmp_path)
    _suite(monkeypatch, [_ok("lint")])
    payload = _run(wt)
    assert "stamp_write_failed" not in payload, payload
    assert stamps_in(decoy_common) == []
    assert len(stamps_in(common_of(app))) == 1
    trust = tr.resolve(tr.anchor(app), wt)
    with gate_stamp.pinned_for(trust):
        assert gate_stamp.check(wt, trust.t).ok


def test_the_stop_hook_ignores_a_forged_stamp_in_a_decoy(app: Path, tmp_path: Path) -> None:
    hook = load_hook("stop_full_gate", "0104pinned")
    wt = worktree(app)
    redirect_to_clone(wt, tmp_path)
    gate_stamp.record(wt, app, gate_stamp.digest(wt), "promote", [])  # lands in the decoy
    candidate = hook.TicketContext("0001-w", None, wt.parent, wt)
    section = hook.stamp_section(candidate, app)
    assert section is not None and section.startswith("no passing gate stamp: no stamp")


def test_pinned_for_refuses_a_checkout_without_a_record(app: Path) -> None:
    wt = worktree(app)
    trust = tr.resolve(tr.anchor(app), wt)
    assert trust.checkout is not None
    blank = tr.Trust(directory=trust.directory, t=trust.t, trusted=True, offset=trust.offset,
                     checkout=tr.Checkout(trust.checkout.path, "", trust.checkout.head),
                     main=trust.main, common_dir=trust.common_dir)
    with pytest.raises(gate_stamp.StampError, match="no worktree record"):
        gate_stamp.pinned_for(blank)


def test_a_linked_worktree_whose_record_is_named_main_uses_its_record(app: Path) -> None:
    wt = worktree(app, "main-copy", where=app / ".worktrees" / "main")
    trust = tr.resolve(tr.anchor(app), wt)
    assert trust.checkout is not None and trust.checkout.record == "main"
    env = gate_stamp.record_env(trust)
    assert env is not None
    assert env["GIT_DIR"] == str(common_of(app) / "worktrees" / "main")


def test_a_nested_repository_is_refused(app: Path) -> None:
    wt = worktree(app)
    nested = wt / "vendored"
    nested.mkdir()
    subprocess.run(["git", "init", "-q", str(nested)], check=True)
    trust = tr.resolve(tr.anchor(app), nested)
    with pytest.raises(gate_stamp.StampError, match="submodule or nested repository"):
        gate_stamp.pinned_for(trust)
    with pytest.raises(thp.LayoutError, match="submodule or nested repository"):
        thp.resolve(nested, trust)


def test_relative_record_paths_are_resolved_against_the_record(app: Path) -> None:
    wt = worktree(app)
    record = common_of(app) / "worktrees" / "w" / "gitdir"
    absolute = Path(record.read_text().strip())
    record.write_text(str(Path("..") / ".." / ".." / absolute.relative_to(app.parent)) + "\n")
    (listed,) = [c for c in tr.checkouts(tr.anchor(app)) if c.path == wt.parent.resolve()]
    assert listed.record == "w"


def test_non_ascii_digits_are_not_a_version() -> None:
    assert gate_stamp.version_key("1.\u00b2.0") is None
    assert gate_stamp.version_key("1.14.0") == (1, 14, 0)


def test_the_stop_hook_diffs_through_the_record_not_a_decoy(app: Path, tmp_path: Path) -> None:
    hook = load_hook("stop_full_gate", "0104diff")
    wt = worktree(app)
    (wt / "mod.py").write_text("X = 1  # noqa\n")
    git(wt, "commit", "-qam", "bare suppression")
    redirect_to_clone(wt, tmp_path)
    decoy = tmp_path / "decoy"
    git(decoy, "update-ref", "refs/heads/main", git(wt, "rev-parse", "HEAD"))  # hides the line
    assert hook.unexplained_suppressions(wt) == []  # through the decoy: nothing added
    candidate = hook.TicketContext("0001-w", None, wt.parent, wt)
    reported = hook.unexplained_suppressions(wt, hook._record_env(candidate, app))
    assert reported and "noqa" in "".join(reported)
