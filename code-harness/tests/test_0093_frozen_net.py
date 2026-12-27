"""Ticket 0093: the frozen-net gate (FR-1..FR-7, FR-11) in the real nested layout.

The repository's top level holds a project directory ``app/``; worktrees live
under ``<main>/app/.worktrees/<slug>`` and the gate runs on ``<worktree>/app``.
"""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
from pathlib import Path

import pytest

from gates import frozen_net as fn
from gates import policy
from lib import test_harness_paths as thp
from lib.models import GateResult, LanguageResult, StackName

GIT = ["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c", "commit.gpgsign=false"]
NET = "tests/test_char.py"


def git(repo: Path, *args: str) -> str:
    return subprocess.run([*GIT, "-C", str(repo), *args], check=True, capture_output=True,
                          text=True).stdout.strip()


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def write_manifest(project: Path, files: list[Path], *, header: str = "# format: frozen-net/1\n") -> None:
    lines = [f"{os.path.realpath(f)}\t{sha(f.read_bytes())}\n" for f in files]
    (project / ".test-harness").mkdir(exist_ok=True)
    (project / thp.MANIFEST_REL).write_text(header + "".join(lines), encoding="utf-8")


@pytest.fixture(autouse=True)
def anchor_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """Restore ``$CLAUDE_PROJECT_DIR`` after each test: :func:`make_repo` points it
    at the repository it builds, the way the server is anchored on its project."""
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", os.environ.get("CLAUDE_PROJECT_DIR", os.getcwd()))


def make_repo(root: Path, *, branch: str = "main") -> Path:
    """A repo at ``root`` with project ``app/`` holding one net file; returns the
    project. The trusted anchor (ticket 0104) moves to the new repository."""
    root.mkdir(parents=True)
    os.environ["CLAUDE_PROJECT_DIR"] = str(root)
    subprocess.run(["git", "init", "-q", "-b", branch, str(root)], check=True)
    app = root / "app"
    (app / "tests").mkdir(parents=True)
    (app / NET).write_text("def test_char():\n    assert 1\n")
    (app / "mod.py").write_text("X = 1\n")
    (root / ".gitignore").write_text("app/.worktrees/\n")
    git(root, "add", "-A")
    git(root, "commit", "-qm", "seed")
    return app


def freeze(app: Path) -> None:
    write_manifest(app, [app / NET])
    git(app, "add", "-A")
    git(app, "commit", "-qm", "freeze")


def worktree(app: Path, slug: str = "w") -> Path:
    """A linked worktree on branch ``ticket/<slug>``; returns its ``app`` directory."""
    path = app / ".worktrees" / slug
    git(app, "worktree", "add", "-q", "-b", f"ticket/{slug}", str(path))
    return path / "app"


def codes(result: GateResult | None) -> list[str]:
    assert result is not None
    return sorted(e.code or "" for e in result.errors)


@pytest.fixture
def app(tmp_path: Path) -> Path:
    return make_repo(tmp_path / "repo")


# --------------------------------------------------------------------------- FR-2


def test_layout_maps_a_nested_worktree_onto_the_main_checkout(app: Path) -> None:
    freeze(app)
    wt = worktree(app)
    layout = thp.resolve(wt)
    main = app.parent.resolve()
    assert (layout.main, layout.in_worktree) == (main, True)
    assert layout.candidates == (main / "app", main)
    assert layout.in_gated(main / "app") == wt.resolve()


def test_layout_through_a_symlinked_root(app: Path, tmp_path: Path) -> None:
    freeze(app)
    link = tmp_path / "link"
    link.symlink_to(app.parent)
    layout = thp.resolve(link / "app")
    assert layout.main == app.parent.resolve()
    assert fn.run_frozen_net_gate(link / "app") is not None


def test_ancestor_manifest_applies_to_a_subdirectory(app: Path) -> None:
    freeze(app)
    (app / NET).write_text("changed\n")
    assert codes(fn.run_frozen_net_gate(app / "tests")) == [fn.CHANGED]


def test_common_dir_not_a_checkout_is_tool_error_only_with_a_manifest(tmp_path: Path) -> None:
    bare = tmp_path / "bare.git"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(bare)], check=True)
    seed = make_repo(tmp_path / "seed")
    git(seed, "push", "-q", str(bare), "main")
    wt = tmp_path / "wt"
    subprocess.run([*GIT, "-C", str(bare), "worktree", "add", "-q", str(wt), "main"], check=True,
                   capture_output=True)
    assert fn.run_frozen_net_gate(wt / "app") is None
    write_manifest(wt / "app", [wt / "app" / NET])
    assert codes(fn.run_frozen_net_gate(wt / "app")) == [fn.TOOL_ERROR]


def test_outside_git_without_a_manifest_adds_no_result(tmp_path: Path) -> None:
    (tmp_path / "plain").mkdir()
    assert fn.run_frozen_net_gate(tmp_path / "plain") is None


# --------------------------------------------------------------------------- FR-6


def test_main_checkout_outcomes(app: Path) -> None:
    assert fn.run_frozen_net_gate(app) is None
    freeze(app)
    result = fn.run_frozen_net_gate(app)
    assert result is not None and result.passed and result.gate == "frozen-net"
    (app / NET).write_text("edited\n")
    assert codes(fn.run_frozen_net_gate(app)) == [fn.CHANGED]
    (app / NET).unlink()
    assert codes(fn.run_frozen_net_gate(app)) == [fn.MISSING]


def test_main_checkout_trusts_its_uncommitted_working_manifest(app: Path) -> None:
    write_manifest(app, [app / NET])
    assert fn.run_frozen_net_gate(app).passed  # type: ignore[union-attr]  # None would fail the test anyway
    (app / NET).write_text("edited\n")
    assert codes(fn.run_frozen_net_gate(app)) == [fn.CHANGED]


# --------------------------------------------------------------------------- FR-3, FR-4, FR-5


def test_untouched_worktree_passes(app: Path) -> None:
    freeze(app)
    result = fn.run_frozen_net_gate(worktree(app))
    assert result is not None and result.passed


def test_branch_edits_deletes_or_renames_a_net_file(app: Path) -> None:
    freeze(app)
    wt = worktree(app)
    (wt / NET).write_text("edited\n")
    assert codes(fn.run_frozen_net_gate(wt)) == [fn.CHANGED]
    git(wt, "checkout", "--", NET)
    (wt / NET).unlink()
    assert codes(fn.run_frozen_net_gate(wt)) == [fn.MISSING]
    git(wt, "checkout", "--", NET)
    git(wt, "mv", NET, "tests/test_moved.py")
    assert codes(fn.run_frozen_net_gate(wt)) == [fn.MISSING]


@pytest.mark.parametrize("change", ["edit", "add", "delete", "delete-dir"])
def test_branch_changes_its_manifest(app: Path, change: str) -> None:
    if change == "add":
        wt = worktree(app)
        write_manifest(wt, [wt / NET])
    else:
        freeze(app)
        wt = worktree(app)
        manifest = wt / thp.MANIFEST_REL
        if change == "edit":
            manifest.write_text(manifest.read_text() + "# note\n")
        elif change == "delete":
            manifest.unlink()
        else:
            manifest.unlink()
            manifest.parent.rmdir()
    assert codes(fn.run_frozen_net_gate(wt)) == [fn.MANIFEST_CHANGED]


def test_worktree_reads_the_merge_base_blob_not_the_main_working_file(app: Path) -> None:
    freeze(app)
    wt = worktree(app)
    # Rewriting the main checkout's net file cannot make the branch's edit pass.
    (wt / NET).write_text("edited\n")
    (app / NET).write_text("edited\n")
    assert codes(fn.run_frozen_net_gate(wt)) == [fn.CHANGED]


def test_net_frozen_on_main_after_branching_is_stale_base(app: Path) -> None:
    wt = worktree(app)
    freeze(app)  # committed on main after the branch point
    assert codes(fn.run_frozen_net_gate(wt)) == [fn.STALE_BASE]


def test_net_frozen_but_uncommitted_on_main_is_stale_base(app: Path) -> None:
    wt = worktree(app)
    write_manifest(app, [app / NET])
    assert codes(fn.run_frozen_net_gate(wt)) == [fn.STALE_BASE]


def test_main_working_manifest_edited_after_branching_is_stale_base(app: Path) -> None:
    freeze(app)
    wt = worktree(app)
    manifest = app / thp.MANIFEST_REL
    manifest.write_text(manifest.read_text() + "# re-frozen\n")
    assert codes(fn.run_frozen_net_gate(wt)) == [fn.STALE_BASE]


def test_net_refrozen_on_main_after_branching_is_stale_base(app: Path) -> None:
    freeze(app)
    wt = worktree(app)
    (app / NET).write_text("new content\n")
    write_manifest(app, [app / NET])
    git(app, "commit", "-qam", "re-freeze")
    assert codes(fn.run_frozen_net_gate(wt)) == [fn.STALE_BASE]
    # Once rebased onto main, the base holds the new manifest and the branch passes.
    git(wt, "rebase", "-q", "main")
    assert fn.run_frozen_net_gate(wt).passed  # type: ignore[union-attr]  # None would fail anyway


def test_base_file_drifted_from_its_manifest_is_stale_base(app: Path) -> None:
    write_manifest(app, [app / NET])
    (app / NET).write_text("committed differently\n")
    git(app, "add", "-A")
    git(app, "commit", "-qm", "inconsistent freeze")
    wt = worktree(app)
    assert codes(fn.run_frozen_net_gate(wt)) == [fn.STALE_BASE]


def test_detached_or_switched_main_still_anchors_on_refs_heads_main(app: Path) -> None:
    freeze(app)
    wt = worktree(app)
    (wt / NET).write_text("edited\n")
    write_manifest(wt, [wt / NET])
    git(wt, "commit", "-qam", "branch re-freezes its own edit")
    git(app, "checkout", "-q", "--detach", "ticket/w")
    assert fn.MANIFEST_CHANGED in codes(fn.run_frozen_net_gate(wt))


def test_tag_named_main_is_ignored(app: Path) -> None:
    git(app, "tag", "main", "HEAD")  # the pre-freeze commit
    freeze(app)
    wt = worktree(app)
    result = fn.run_frozen_net_gate(wt)
    assert result is not None and result.passed  # a tag-anchored base would see no manifest


def test_only_master_is_used(tmp_path: Path) -> None:
    app = make_repo(tmp_path / "repo", branch="master")
    freeze(app)
    wt = worktree(app)
    (wt / NET).write_text("edited\n")
    assert codes(fn.run_frozen_net_gate(wt)) == [fn.CHANGED]


def test_no_base_branch_with_a_manifest_is_tool_error(tmp_path: Path) -> None:
    app = make_repo(tmp_path / "repo", branch="trunk")
    freeze(app)
    assert codes(fn.run_frozen_net_gate(worktree(app))) == [fn.TOOL_ERROR]


def test_no_common_ancestor_with_a_manifest_is_tool_error(app: Path) -> None:
    freeze(app)
    wt_root = app / ".worktrees" / "orphan"
    git(app, "worktree", "add", "-q", "--detach", str(wt_root))
    git(wt_root, "checkout", "-q", "--orphan", "lonely")
    write_manifest(wt_root / "app", [wt_root / "app" / NET])
    git(wt_root, "add", "-A")
    git(wt_root, "commit", "-qm", "orphan")
    assert codes(fn.run_frozen_net_gate(wt_root / "app")) == [fn.TOOL_ERROR]


def test_gitattributes_eol_conversion_applies_to_the_base_blob(app: Path) -> None:
    (app.parent / ".gitattributes").write_text("*.py text eol=crlf\n")
    git(app, "add", "-A")
    git(app, "commit", "-qm", "attrs")
    git(app, "rm", "-q", "--cached", "-r", ".")
    git(app, "reset", "-q", "--hard")
    assert b"\r\n" in (app / NET).read_bytes()
    freeze(app)  # recorded over the CRLF checkout
    wt = worktree(app)
    result = fn.run_frozen_net_gate(wt)
    assert result is not None and result.passed, result


def test_branch_replacing_the_net_directory_with_a_file_is_missing(app: Path) -> None:
    freeze(app)
    wt = worktree(app)
    git(wt, "rm", "-rq", "tests")
    (wt / "tests").write_text("not a directory\n")
    assert codes(fn.run_frozen_net_gate(wt)) == [fn.MISSING]


@pytest.mark.skipif(os.geteuid() == 0, reason="root reads any file")
def test_unreadable_net_file_is_tool_error(app: Path) -> None:
    freeze(app)
    (app / NET).chmod(0)
    try:
        assert codes(fn.run_frozen_net_gate(app)) == [fn.TOOL_ERROR]
    finally:
        (app / NET).chmod(0o644)


@pytest.mark.skipif(os.geteuid() == 0, reason="root reads any directory")
@pytest.mark.parametrize("in_worktree", [False, True])
def test_unsearchable_manifest_directory_is_tool_error(app: Path, in_worktree: bool) -> None:
    freeze(app)
    gated = worktree(app) if in_worktree else app
    state = gated / ".test-harness"
    state.chmod(0)
    try:
        assert codes(fn.run_frozen_net_gate(gated)) == [fn.TOOL_ERROR]
    finally:
        state.chmod(0o755)


@pytest.mark.skipif(os.geteuid() == 0, reason="root reads any file")
def test_unreadable_file_keeps_the_other_findings(app: Path) -> None:
    other = app / "tests" / "test_other.py"
    other.write_text("def test_o():\n    assert 1\n")
    write_manifest(app, [app / NET, other])
    (app / NET).chmod(0)
    other.write_text("edited\n")
    try:
        assert codes(fn.run_frozen_net_gate(app)) == [fn.CHANGED, fn.TOOL_ERROR]
    finally:
        (app / NET).chmod(0o644)


@pytest.mark.skipif(os.geteuid() == 0, reason="root reads any directory")
def test_layout_failure_with_an_unsearchable_manifest_directory_is_reported(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path))
    plain = tmp_path / "plain"
    state = plain / ".test-harness"
    state.mkdir(parents=True)
    state.chmod(0)
    try:
        assert thp.manifest_near(plain) is True
        assert codes(fn.run_frozen_net_gate(plain)) == [fn.TOOL_ERROR]
    finally:
        state.chmod(0o755)


def test_failed_net_blob_read_after_the_trusted_manifest_is_tool_error(
        app: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    freeze(app)
    wt = worktree(app)
    # No working manifest in either checkout: only the merge-base blob applies.
    (wt / thp.MANIFEST_REL).unlink()
    (app / thp.MANIFEST_REL).unlink()
    (wt / NET).write_text("edited\n")
    real = thp.read_blob

    def flaky(main: Path, commit: str, path: str) -> bytes | None:
        if path.endswith(NET):
            raise thp.LayoutError("filter driver failed")
        return real(main, commit, path)

    monkeypatch.setattr(thp, "read_blob", flaky)
    # Before the fix this skipped silently and returned None.
    assert codes(fn.run_frozen_net_gate(wt)) == [fn.TOOL_ERROR]


def test_layout_failure_ignores_manifests_above_the_known_top_level(tmp_path: Path) -> None:
    (tmp_path / thp.MANIFEST_REL).parent.mkdir()
    (tmp_path / thp.MANIFEST_REL).write_text("# format: frozen-net/1\n")
    inner = tmp_path / "inner"
    assert thp.manifest_near(inner / "x", top=inner) is False
    assert thp.manifest_near(inner / "x") is True


# --------------------------------------------------------------------------- FR-7


@pytest.mark.parametrize("body", [
    "not a valid line\n",
    "/etc/passwd\t" + "0" * 64 + "\n",
    "relative/path.py\t" + "0" * 64 + "\n",
])
def test_bad_manifest_entries_are_tool_errors(app: Path, body: str) -> None:
    (app / ".test-harness").mkdir()
    (app / thp.MANIFEST_REL).write_text("# format: frozen-net/1\n" + body)
    assert codes(fn.run_frozen_net_gate(app)) == [fn.TOOL_ERROR]


def test_unknown_format_version_is_tool_error(app: Path) -> None:
    write_manifest(app, [app / NET], header="# format: frozen-net/2\n")
    assert codes(fn.run_frozen_net_gate(app)) == [fn.TOOL_ERROR]


def test_unreadable_manifest_is_tool_error(app: Path) -> None:
    (app / thp.MANIFEST_REL).parent.mkdir()
    (app / thp.MANIFEST_REL).write_bytes(b"\xff\xfe\x00bad")
    assert codes(fn.run_frozen_net_gate(app)) == [fn.TOOL_ERROR]


def test_manifest_without_a_format_line_is_v1(app: Path) -> None:
    write_manifest(app, [app / NET], header="")
    assert fn.run_frozen_net_gate(app).passed  # type: ignore[union-attr]  # None would fail anyway


# --------------------------------------------------------------------------- FR-1


def _stub_suite(monkeypatch: pytest.MonkeyPatch, calls: list[str]) -> None:
    import gates

    def secrets(_d: Path) -> GateResult:
        calls.append("secrets")
        return GateResult("secrets", True, [], 0)

    def language(*_a: object, **_k: object) -> list[GateResult]:
        calls.append("language")
        return [GateResult("lint", True, [], 0)]

    monkeypatch.setattr("gates.secrets.run_secrets_gate", secrets)
    monkeypatch.setattr(gates, "_language_suite_on_dir", language)
    monkeypatch.setattr("gates.dep_audit.dep_audit_enabled", lambda _d: False)
    monkeypatch.setattr(gates, "_append_sast_gate", lambda results, d: None)


def test_suite_order_and_fail_fast(app: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import gates

    calls: list[str] = []
    _stub_suite(monkeypatch, calls)
    freeze(app)
    names = [r.gate for r in gates.run_suite_on_dir("python", str(app))]
    assert names[:3] == ["secrets", "frozen-net", "lint"]
    (app / NET).write_text("edited\n")
    calls.clear()
    results = gates.run_suite_on_dir("python", str(app), fail_fast=True)
    assert [r.gate for r in results] == ["secrets", "frozen-net"]
    assert calls == ["secrets"]
    results = gates.run_suite_on_dir("python", str(app), fail_fast=False)
    assert [r.gate for r in results][:3] == ["secrets", "frozen-net", "lint"]


def test_no_manifest_leaves_the_payload_unchanged(app: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import gates
    from lib import server

    calls: list[str] = []
    _stub_suite(monkeypatch, calls)
    with_gate = server.gate_run_on_dir(str(app), "python", str(app), fail_fast=False)
    monkeypatch.setattr(fn, "run_frozen_net_gate", lambda d: None)
    monkeypatch.setattr("gates.frozen_net.run_frozen_net_gate", lambda d: None)
    without = server.gate_run_on_dir(str(app), "python", str(app), fail_fast=False)

    def strip(payload: str) -> object:
        data = json.loads(payload)
        for lang in data.get("languages", [data]):
            for result in lang.get("results", lang.get("gates", [])):
                result.pop("duration_ms", None)
        data.pop("duration_ms", None)
        return data

    assert "frozen-net" not in with_gate
    assert strip(with_gate) == strip(without)
    assert [r.gate for r in gates.run_suite_on_dir("python", str(app))] == ["secrets", "lint"]


# --------------------------------------------------------------------------- FR-11


def test_policy_fixes_frozen_net_as_required_pause() -> None:
    rules = {r.gate: r for r in policy.load_policy("")}
    for language in ("python", "typescript", "go", "rust"):
        rule = rules[f"{language}.frozen-net"]
        assert (rule.required, rule.on_block) == (True, "pause_for_human")
    assert rules["python.lint"].on_block == "fail"


@pytest.mark.parametrize("line", [
    'python.frozen-net.on_block = "warn"',
    "python.frozen-net.required = false",
    'go.frozen-net.depends_on = "go.test"',
])
def test_any_frozen_net_policy_key_is_a_config_error(line: str) -> None:
    with pytest.raises(policy.PolicyConfigError):
        policy.load_policy(f"```gates\n[policy]\n{line}\n```\n")


def test_failing_frozen_net_pauses_for_the_lead() -> None:
    failing = GateResult("frozen-net", False, [fn._error(fn.CHANGED, "x")], 0)
    verdict = policy.evaluate_promotion(
        [LanguageResult(StackName.PYTHON, [GateResult("secrets", True, [], 0), failing])], [], policy.load_policy(""))
    assert verdict.outcome == "pause_for_human"
    assert verdict.blocking_gates == ("python.frozen-net",)


def test_every_code_has_a_remedy() -> None:
    assert set(fn.REMEDIES) == {fn.CHANGED, fn.MISSING, fn.MANIFEST_CHANGED, fn.STALE_BASE, fn.TOOL_ERROR}
