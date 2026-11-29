"""Value types shared across the eval runner.

Everything here is immutable data: loading, executing and scoring live in their
own modules and exchange these types, so each module can be tested alone.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any


class Family(str, Enum):
    """Command families a harness restructure can move (FR-12)."""

    DESIGN = "design"
    BUILD = "build"
    CRITIC = "critic"
    TESTGEN = "testgen"


class Status(str, Enum):
    """Outcome of one run.

    Only PASS and FAIL describe the harness. INFRA_ERROR (container, network,
    API, rate limit, grader crash) and BUDGET_ABORTED are excluded from pass
    rates and counted on their own (FR-9, FR-11).
    """

    PASS = "pass"
    FAIL = "fail"
    INFRA_ERROR = "infra_error"
    BUDGET_ABORTED = "budget_aborted"

    @property
    def is_scored(self) -> bool:
        return self in (Status.PASS, Status.FAIL)


@dataclass(frozen=True)
class Step:
    """One headless invocation: a logical command plus its argument text."""

    command: str
    args: str = ""


@dataclass(frozen=True)
class Task:
    """A fixture, the steps the agent runs on it, and how to grade the result.

    `outputs` are glob patterns relative to the workspace. Only files matching
    them are carried into the grading tree (FR-2).
    """

    id: str
    family: Family
    steps: tuple[Step, ...]
    outputs: tuple[str, ...]
    root: Path
    timeout_s: int = 900

    @property
    def fixture_dir(self) -> Path:
        return self.root / "fixture"

    @property
    def grader_dir(self) -> Path:
        return self.root / "grader"

    @property
    def reference_dir(self) -> Path:
        return self.root / "reference"


@dataclass(frozen=True)
class PluginSet:
    """Which plugin directories a revision loads and what each logical command
    maps to (FR-4). Two revisions with different layouts stay comparable
    because tasks only name logical commands.
    """

    name: str
    plugins: tuple[str, ...]
    commands: dict[str, str]
    strip_dirs: tuple[str, ...] = ()
    strip_files: tuple[str, ...] = ()

    def slash_command(self, step: Step) -> str:
        try:
            template = self.commands[step.command]
        except KeyError as exc:
            raise KeyError(
                f"plugin set {self.name!r} has no mapping for logical command {step.command!r}"
            ) from exc
        return f"{template} {step.args}".strip()


@dataclass(frozen=True)
class Revision:
    """A labelled harness revision under test."""

    label: str
    git_rev: str
    plugin_set: PluginSet


@dataclass
class RunRecord:
    """One (task, revision, repeat) execution, as written to runs.jsonl."""

    run_id: str
    task_id: str
    family: str
    revision: str
    repeat: int
    order: int
    status: Status
    cost_usd: float = 0.0
    duration_s: float = 0.0
    model: str | None = None
    cli_version: str | None = None
    error: str | None = None
    detail: dict[str, Any] = field(default_factory=dict)

    def to_json(self) -> dict[str, Any]:
        data = asdict(self)
        data["status"] = self.status.value
        return data

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> RunRecord:
        return cls(**{**data, "status": Status(data["status"])})
