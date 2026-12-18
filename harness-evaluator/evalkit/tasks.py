"""Load task definitions from one or more task directories.

The development corpus lives in `harness-evaluator/tasks/`. A held-back set lives in a
separate private repository and is passed by path; it is loaded the same way
and is never copied anywhere an agent can see.
"""

from __future__ import annotations

import tomllib
from collections.abc import Iterable
from pathlib import Path

from .model import Family, Step, Task

TASK_FILE = "task.toml"


class TaskError(ValueError):
    """A task directory is malformed."""


def load_task(root: Path) -> Task:
    with (root / TASK_FILE).open("rb") as fh:
        raw = tomllib.load(fh)
    try:
        task = Task(
            id=raw["id"],
            family=Family(raw["family"]),
            steps=tuple(Step(s["command"], s.get("args", "")) for s in raw["steps"]),
            outputs=tuple(raw["outputs"]),
            root=root.resolve(),
            timeout_s=int(raw.get("timeout_s", 900)),
        )
    except (KeyError, ValueError) as exc:
        raise TaskError(f"{root}: {exc}") from exc
    if task.id != root.name:
        raise TaskError(f"{root}: id {task.id!r} must equal the directory name")
    if not task.steps or not task.outputs:
        raise TaskError(f"{root}: steps and outputs must be non-empty")
    for required in (task.fixture_dir, task.grader_dir / "grade.py", task.reference_dir):
        if not required.exists():
            raise TaskError(f"{root}: missing {required.relative_to(root)}")
    return task


def load_tasks(dirs: Iterable[Path], only: Iterable[str] | None = None) -> list[Task]:
    wanted = set(only) if only else None
    tasks: dict[str, Task] = {}
    for base in dirs:
        for child in sorted(p for p in base.iterdir() if (p / TASK_FILE).is_file()):
            task = load_task(child)
            if task.id in tasks:
                raise TaskError(f"duplicate task id {task.id!r} in {base}")
            if wanted is None or task.id in wanted:
                tasks[task.id] = task
    if wanted and (missing := wanted - tasks.keys()):
        raise TaskError(f"unknown task id(s): {', '.join(sorted(missing))}")
    return list(tasks.values())
