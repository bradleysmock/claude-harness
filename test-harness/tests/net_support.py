"""Repositories, manifests and hook runs for the ticket 0106 tests."""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
from pathlib import Path

PLUGIN = Path(__file__).resolve().parent.parent
SCRIPTS = PLUGIN / "scripts"


def git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True,
                          check=True).stdout.strip()


def make_repo(top: Path) -> Path:
    """A git repo on ``main`` with one committed test file; returns its top level."""
    top.mkdir(parents=True)
    subprocess.run(["git", "init", "-q", "-b", "main", str(top)], check=True)
    git(top, "config", "user.email", "dev@x.c")
    git(top, "config", "user.name", "dev")
    (top / "tests").mkdir()
    (top / "tests" / "test_net.py").write_text("def test_a():\n    assert True\n")
    (top / "src.py").write_text("X = 1\n")
    (top / ".gitignore").write_text(".worktrees/\n")
    git(top, "add", "-A")
    git(top, "commit", "-qm", "seed")
    return top.resolve()


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def write_manifest(project: Path, files: list[Path], header: str = "# format: frozen-net/1\n") -> Path:
    manifest = project / ".test-harness" / "frozen-net.txt"
    manifest.parent.mkdir(parents=True, exist_ok=True)
    manifest.write_text(header + "".join(f"{os.path.realpath(f)}\t{sha(f)}\n" for f in files))
    return manifest


def hook_command() -> str:
    """The exact command ``hooks.json`` declares."""
    hooks = json.loads((PLUGIN / "hooks" / "hooks.json").read_text())
    (entry,) = hooks["hooks"]["PreToolUse"]
    (hook,) = entry["hooks"]
    return hook["command"]


def run_hook(payload: object | str, cwd: Path, *, env: dict[str, str] | None = None,
             project: Path | None = None) -> subprocess.CompletedProcess[str]:
    """Run the declared hook command with ``bash -c``, as Claude Code does."""
    text = payload if isinstance(payload, str) else json.dumps(payload)
    run_env = {**os.environ, "CLAUDE_PLUGIN_ROOT": str(PLUGIN),
               "CLAUDE_PROJECT_DIR": str(project or cwd), **(env or {})}
    return subprocess.run(["bash", "-c", hook_command()], input=text, cwd=cwd, env=run_env,
                          capture_output=True, text=True, timeout=60)


def edit(tool: str, path: Path) -> dict:
    key = "notebook_path" if tool == "NotebookEdit" else "file_path"
    return {"tool_name": tool, "tool_input": {key: str(path)}}


def script(name: str, *args: str, cwd: Path, env: dict[str, str] | None = None
           ) -> subprocess.CompletedProcess[str]:
    run_env = {k: v for k, v in os.environ.items() if k != "CLAUDE_PROJECT_DIR"}
    run_env.update(env or {})
    return subprocess.run(["bash", str(SCRIPTS / name), *args], cwd=cwd, env=run_env,
                          capture_output=True, text=True, timeout=120)
