"""Ticket 0106 FR-1..FR-4: the declared hook command runs, reads its payload,
finds the manifests that apply and fails closed."""
from __future__ import annotations

import json
import os
from pathlib import Path

import pytest
from net_support import (
    PLUGIN,
    edit,
    git,
    hook_command,
    make_repo,
    run_hook,
    write_manifest,
)

TOOLS = ["Write", "Edit", "MultiEdit", "NotebookEdit"]


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    top = make_repo(tmp_path / "repo")
    write_manifest(top, [top / "tests" / "test_net.py"])
    git(top, "add", "-A")
    git(top, "commit", "-qm", "freeze")
    return top


def test_the_hook_is_declared_for_every_file_tool() -> None:
    hooks = json.loads((PLUGIN / "hooks" / "hooks.json").read_text())
    assert hooks["hooks"]["PreToolUse"][0]["matcher"] == "Write|Edit|MultiEdit|NotebookEdit"
    assert hook_command() == 'bash "${CLAUDE_PLUGIN_ROOT}/scripts/net-guard.sh"'
    assert "<<" not in (PLUGIN / "scripts" / "net-guard.sh").read_text()  # no heredoc Python


@pytest.mark.parametrize("tool", TOOLS)
def test_a_frozen_file_is_denied_and_another_allowed(repo: Path, tool: str) -> None:
    denied = run_hook(edit(tool, repo / "tests" / "test_net.py"), repo)
    assert denied.returncode == 2, denied.stderr
    assert "FROZEN" in denied.stderr
    allowed = run_hook(edit(tool, repo / "src.py"), repo)
    assert allowed.returncode == 0, allowed.stderr


def test_a_relative_target_is_resolved(repo: Path) -> None:
    payload = {"tool_name": "Edit", "tool_input": {"file_path": "tests/test_net.py"}, "cwd": str(repo)}
    assert run_hook(payload, repo).returncode == 2


def test_other_tools_pass(repo: Path) -> None:
    assert run_hook({"tool_name": "Bash", "tool_input": {"command": "ls"}}, repo).returncode == 0


def test_a_nested_project_manifest_applies(tmp_path: Path) -> None:
    top = make_repo(tmp_path / "repo")
    sub = top / "pkg"
    (sub / "tests").mkdir(parents=True)
    (sub / "tests" / "test_x.py").write_text("x\n")
    write_manifest(sub, [sub / "tests" / "test_x.py"])
    assert run_hook(edit("Edit", sub / "tests" / "test_x.py"), top).returncode == 2
    assert run_hook(edit("Edit", top / "src.py"), top).returncode == 0


@pytest.mark.parametrize("branch_copy", [True, False])
def test_a_linked_worktree_counterpart_is_denied(repo: Path, tmp_path: Path, branch_copy: bool) -> None:
    linked = tmp_path / "linked"
    git(repo, "worktree", "add", "-q", "-b", "side", str(linked))
    if not branch_copy:
        (linked / ".test-harness" / "frozen-net.txt").unlink()  # the main copy still applies
    out = run_hook(edit("Edit", linked / "tests" / "test_net.py"), linked)
    assert out.returncode == 2, out.stderr
    allowed = run_hook(edit("Edit", linked / "src.py"), linked)
    assert allowed.returncode == 0, allowed.stderr


def test_a_hard_link_to_a_frozen_file_is_denied(repo: Path) -> None:
    os.link(repo / "tests" / "test_net.py", repo / "alias.py")
    assert run_hook(edit("Write", repo / "alias.py"), repo).returncode == 2


def test_a_case_variant_is_denied_on_a_case_insensitive_filesystem(repo: Path) -> None:
    variant = repo / "TESTS" / "test_net.py"
    if not variant.exists():
        pytest.skip("case-sensitive filesystem")
    assert run_hook(edit("Edit", variant), repo).returncode == 2


def test_the_manifest_itself_is_denied(repo: Path) -> None:
    assert run_hook(edit("Write", repo / ".test-harness" / "frozen-net.txt"), repo).returncode == 2


@pytest.mark.parametrize("payload", [
    "not json", "[]", json.dumps({"tool_name": "Edit", "tool_input": {}}),
    json.dumps({"tool_name": "Write"}), json.dumps({"tool_name": "Edit", "tool_input": {"file_path": 5}}),
])
def test_a_bad_payload_with_a_manifest_is_denied(repo: Path, payload: str) -> None:
    out = run_hook(payload, repo)
    assert out.returncode == 2, (out.returncode, out.stderr)
    assert "BLOCKED" in out.stderr


@pytest.mark.parametrize("body", ["garbage\n", "# format: frozen-net/2\n", "/etc/passwd\t" + "0" * 64 + "\n"])
def test_a_malformed_manifest_is_denied(repo: Path, body: str) -> None:
    (repo / ".test-harness" / "frozen-net.txt").write_text(body)
    out = run_hook(edit("Edit", repo / "src.py"), repo)
    assert out.returncode == 2, out.stderr


def test_no_python_with_a_manifest_is_denied(repo: Path, tmp_path: Path) -> None:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    for tool in ("git", "dirname", "bash"):
        target = next(Path(d) / tool for d in os.environ["PATH"].split(os.pathsep) if (Path(d) / tool).exists())
        (bin_dir / tool).symlink_to(target)
    out = run_hook(edit("Edit", repo / "src.py"), repo, env={"PATH": str(bin_dir)})
    assert out.returncode == 2 and "python3 is missing" in out.stderr


def test_a_crashing_guard_denies(tmp_path: Path) -> None:
    top = make_repo(tmp_path / "repo")
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    fake = bin_dir / "python3"
    fake.write_text("#!/bin/sh\nexit 1\n")
    fake.chmod(0o755)
    out = run_hook(edit("Edit", top / "src.py"), top, env={"PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}"})
    assert out.returncode == 2 and "unexpectedly" in out.stderr


def test_without_a_manifest_everything_is_allowed(tmp_path: Path) -> None:
    top = make_repo(tmp_path / "repo")
    assert run_hook(edit("Edit", top / "tests" / "test_net.py"), top).returncode == 0
    assert run_hook("not json", top).returncode == 0
