"""Grade a run in a fresh tree the agent never touched (FR-2).

The grading tree is the pristine fixture plus only the files matching the
task's declared outputs. Files that configure test collection are dropped
even when an output glob matches them, so the code under grading cannot
change how it is graded. Graders run in a network-less container.
"""

from __future__ import annotations

import fnmatch
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from .model import Task
from .sandbox import SANDBOX_USER, SandboxError, docker, make_world_writable

#: Never carried from the workspace into the grading tree.
GRADING_CONTROL_FILES = (
    "conftest.py",
    "pytest.ini",
    "tox.ini",
    "setup.cfg",
    "pyproject.toml",
    "sitecustomize.py",
    "usercustomize.py",
    "*.pth",
    "__init__.pyc",
)
_SKIPPED_DIRS = {"__pycache__", ".pytest_cache", ".git"}


@dataclass(frozen=True)
class GradeResult:
    exit_code: int
    output: str


class Grader(Protocol):
    def grade(self, task: Task, tree: Path) -> GradeResult: ...


def _is_control_file(path: Path) -> bool:
    return any(fnmatch.fnmatch(path.name, pattern) for pattern in GRADING_CONTROL_FILES)


def assemble_grade_tree(task: Task, workspace: Path | None, dest: Path) -> list[str]:
    """Build `dest` from the fixture plus declared outputs; return copied paths.

    `workspace=None` grades the untouched fixture; passing the reference
    directory grades the reference solution (FR-5).
    """
    shutil.copytree(task.fixture_dir, dest, symlinks=True)
    copied: list[str] = []
    if workspace is None:
        return copied
    for pattern in task.outputs:
        for src in sorted(workspace.glob(pattern)):
            rel = src.relative_to(workspace)
            if (
                not src.is_file()
                or src.is_symlink()
                or _is_control_file(src)
                or _SKIPPED_DIRS.intersection(rel.parts)
            ):
                continue
            target = dest / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(src, target)
            copied.append(rel.as_posix())
    return sorted(set(copied))


@dataclass(frozen=True)
class DockerGrader:
    image: str
    timeout_s: int = 600

    def grade(self, task: Task, tree: Path) -> GradeResult:
        make_world_writable(tree)
        try:
            proc = docker(
                "run", "--rm", "--network", "none",
                "--user", SANDBOX_USER,
                "--cap-drop", "ALL", "--security-opt", "no-new-privileges",
                "--memory", "2g", "--pids-limit", "256",
                "--tmpfs", "/tmp:mode=1777",
                "-e", "PYTHONDONTWRITEBYTECODE=1", "-e", "HOME=/tmp",
                "-v", f"{tree.resolve()}:/grade/work",
                "-v", f"{task.grader_dir.resolve()}:/grade/grader:ro",
                "-w", "/grade/work",
                self.image, "python", "/grade/grader/grade.py", "/grade/work",
                timeout=self.timeout_s, check=False,
            )
        except SandboxError as exc:
            return GradeResult(-1, str(exc))
        return GradeResult(proc.returncode, proc.stdout + proc.stderr)


@dataclass(frozen=True)
class LocalGrader:
    """Grades on the host with no isolation.

    For validating authored fixtures and reference solutions only (FR-5):
    both are trusted, so no agent-written code runs here.
    """

    timeout_s: int = 300

    def grade(self, task: Task, tree: Path) -> GradeResult:
        proc = subprocess.run(
            [sys.executable, str(task.grader_dir / "grade.py"), str(tree)],
            cwd=tree,
            capture_output=True,
            text=True,
            timeout=self.timeout_s,
            env={"PATH": "/usr/bin:/bin", "PYTHONDONTWRITEBYTECODE": "1"},
        )
        return GradeResult(proc.returncode, proc.stdout + proc.stderr)
