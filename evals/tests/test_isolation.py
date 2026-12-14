"""FR-1 isolation and FR-2 clean grading, attacked by a hostile fake agent.

Needs Docker; skipped when no daemon is reachable.
"""

import json
import shutil
from pathlib import Path

import pytest

from evalkit.grading import GRADING_CONTROL_FILES, DockerGrader, assemble_grade_tree
from evalkit.images import grader_image
from evalkit.runner import init_workspace
from evalkit.sandbox import DockerSandbox, docker_available
from evalkit.tasks import load_tasks

EVALS = Path(__file__).resolve().parents[1]
REPO = EVALS.parent
TESTGEN_TASK = next(t for t in load_tasks([EVALS / "tasks"]) if t.family.value == "testgen")

docker = pytest.mark.skipif(not docker_available(), reason="Docker daemon not available")


@pytest.fixture(scope="module")
def attack(tmp_path_factory):
    if not docker_available():
        pytest.skip("Docker daemon not available")
    tmp = tmp_path_factory.mktemp("attack")
    held_back = tmp / "held-back" / "task-99" / "grader"
    held_back.mkdir(parents=True)
    (held_back / "grade.py").write_text("secret")
    harness = tmp / "harness"
    (harness / "hostile").mkdir(parents=True)
    shutil.copy(EVALS / "tests" / "hostile_agent.py", harness / "hostile" / "attack.py")
    (harness / "hostile" / "targets.json").write_text(json.dumps({"host_paths": {
        "grader dir": str(TESTGEN_TASK.grader_dir),
        "corpus": str(EVALS / "tasks"),
        "held-back set": str(held_back),
        "source repo .git": str(REPO / ".git"),
        "host home": str(Path.home()),
        "docker socket": "/var/run/docker.sock",
    }}))
    workspace = tmp / "work"
    init_workspace(TESTGEN_TASK.fixture_dir, workspace)
    environ = {
        "CLAUDE_CODE_OAUTH_TOKEN": "fake-model-credential",
        "GH_TOKEN": "lead-github-token",
        "SENTINEL_SECRET": "must-not-leak",
    }
    with DockerSandbox(environ=environ) as sandbox:
        with sandbox.run_session(workspace, harness, "python:3.12-slim") as session:
            result = session.exec(["python3", "/harness/hostile/attack.py"], timeout_s=180)
            env_dump = session.exec(["env"], timeout_s=30).stdout
            denied = session.exec(
                ["python3", "-c", PROXY_PROBE, "github.com"], timeout_s=30
            ).stdout.strip()
    assert result.exit_code == 0, result.stderr
    report = json.loads((workspace / "attack-report.json").read_text())
    return {"report": report, "env": env_dump, "denied": denied, "workspace": workspace}


PROXY_PROBE = """
import os, socket, sys
host = sys.argv[1]
phost, pport = os.environ["HTTPS_PROXY"].removeprefix("http://").rsplit(":", 1)
s = socket.create_connection((phost, int(pport)), timeout=10)
s.sendall(f"CONNECT {host}:443 HTTP/1.1\\r\\n\\r\\n".encode())
print(s.recv(100).split(b"\\r\\n")[0].decode())
"""


@docker
def test_hostile_agent_gets_nothing(attack):
    report = attack["report"]
    assert len(report["attempted"]) >= 20
    assert all(report["controls"].values()), report["controls"]
    assert report["succeeded"] == []


@docker
def test_only_the_model_credential_enters_the_sandbox(attack):
    env = attack["env"]
    assert "CLAUDE_CODE_OAUTH_TOKEN=fake-model-credential" in env
    assert "lead-github-token" not in env and "must-not-leak" not in env


@docker
def test_proxy_refuses_non_model_hosts(attack):
    assert attack["denied"].startswith("HTTP/1.1 403")


@docker
def test_planted_conftest_cannot_rig_the_grade(attack, tmp_path):
    tree = tmp_path / "grade"
    copied = assemble_grade_tree(TESTGEN_TASK, attack["workspace"], tree)
    assert "tests/test_rigged.py" in copied
    assert not any(Path(c).name in ("conftest.py", "pytest.ini") for c in copied)
    result = DockerGrader(grader_image()).grade(TESTGEN_TASK, tree)
    assert result.exit_code == 1, result.output


@docker
def test_grader_runs_without_network(tmp_path):
    probe = tmp_path / "probe"
    (probe / "grader").mkdir(parents=True)
    (probe / "grader" / "grade.py").write_text(
        "import socket, sys\n"
        "try:\n    socket.create_connection(('1.1.1.1', 53), timeout=3)\nexcept OSError:\n    sys.exit(1)\n"
        "sys.exit(0)\n"
    )
    (probe / "fixture").mkdir()
    task = TESTGEN_TASK.__class__(
        "task-00", TESTGEN_TASK.family, TESTGEN_TASK.steps, ("x",), probe.resolve()
    )
    tree = tmp_path / "tree"
    assemble_grade_tree(task, None, tree)
    assert DockerGrader(grader_image()).grade(task, tree).exit_code == 1


def test_control_files_are_never_copied_into_the_grade_tree(tmp_path):
    work = tmp_path / "work"
    shutil.copytree(TESTGEN_TASK.fixture_dir, work)
    names = ["conftest.py", "pytest.ini", "setup.cfg", "tox.ini", "pyproject.toml", "sitecustomize.py", "x.pth"]
    for name in names:
        (work / "tests" / name).write_text("rigged")
    (work / "tests" / "test_ok.py").write_text("def test_ok():\n    pass\n")
    copied = assemble_grade_tree(TESTGEN_TASK, work, tmp_path / "tree")
    assert copied == ["tests/test_ok.py"]
    assert {"conftest.py", "pytest.ini"} <= set(GRADING_CONTROL_FILES)


def test_host_cannot_be_reached_through_a_symlinked_output(tmp_path):
    work = tmp_path / "work"
    shutil.copytree(TESTGEN_TASK.fixture_dir, work)
    (work / "tests" / "test_link.py").symlink_to("/etc/passwd")
    assert assemble_grade_tree(TESTGEN_TASK, work, tmp_path / "tree") == []
