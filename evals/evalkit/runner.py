"""Execute an eval session: every (task, revision, repeat) slot, in interleaved
order, until done or the budget is spent.

The runner owns orchestration only. Isolation, agent invocation and grading
are injected, which is how the tests drive it with a fake agent.
"""

from __future__ import annotations

import shutil
import subprocess
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from .agent import Agent
from .budget import Budget
from .classify import grader_infra_reason, infra_reason
from .grading import Grader, assemble_grade_tree
from .model import Revision, RunRecord, Status, Task
from .results import SessionWriter
from .sandbox import RunSession, Sandbox, SandboxError
from .schedule import Slot, interleave

#: Claude Code's result subtype when `--max-budget-usd` stops it.
BUDGET_SUBTYPES = frozenset({"error_max_budget_usd"})


@dataclass(frozen=True)
class PreparedRevision:
    revision: Revision
    commit: str
    harness_dir: Path
    image: str
    inventory: tuple[str, ...]


@dataclass
class SessionPlan:
    tasks: Sequence[Task]
    revisions: Sequence[PreparedRevision]
    repeats: int
    seed: int
    budget_usd: float
    model: str | None = None
    extra_manifest: dict[str, Any] = field(default_factory=dict)


def init_workspace(fixture: Path, dest: Path) -> None:
    """Copy the fixture into a fresh git repository with no remote."""
    shutil.copytree(fixture, dest, symlinks=True)
    git = ["git", "-c", "user.name=eval", "-c", "user.email=eval@localhost", "-c", "init.defaultBranch=main"]
    for args in (["init", "-q"], ["add", "-A"], ["commit", "-q", "--allow-empty", "-m", "fixture"]):
        subprocess.run([*git, *args], cwd=dest, check=True, capture_output=True)


class Runner:
    def __init__(
        self,
        plan: SessionPlan,
        sandbox: Sandbox,
        agent: Agent,
        grader: Grader,
        writer: SessionWriter,
        clock: Callable[[], float] = time.monotonic,
        log: Callable[[str], None] = print,
    ) -> None:
        self.plan = plan
        self.sandbox = sandbox
        self.agent = agent
        self.grader = grader
        self.writer = writer
        self.clock = clock
        self.log = log
        self.budget = Budget(plan.budget_usd)
        self._cli_versions: dict[str, str] = {}

    def run(self) -> dict[str, Any]:
        slots = interleave(
            self.plan.tasks, [p.revision for p in self.plan.revisions], self.plan.repeats, self.plan.seed
        )
        manifest = self._manifest(planned=len(slots))
        self.writer.write_manifest(manifest)
        by_label = {p.revision.label: p for p in self.plan.revisions}
        completed = 0
        stop_reason: str | None = None
        try:
            for slot in slots:
                if self.budget.exhausted:
                    stop_reason = f"budget of ${self.plan.budget_usd:.2f} reached"
                    break
                record = self._run_slot(slot, by_label[slot.revision.label])
                self.writer.append(record)
                completed += 1
                self.log(
                    f"[{completed}/{len(slots)}] {record.task_id} {record.revision} "
                    f"r{record.repeat}: {record.status.value} ${record.cost_usd:.2f}"
                )
                if record.status is Status.BUDGET_ABORTED:
                    stop_reason = "budget reached during a run"
                    break
        except KeyboardInterrupt:
            stop_reason = "interrupted"
        finally:
            manifest.update(
                completed_runs=completed,
                partial=completed < len(slots),
                partial_reason=stop_reason if completed < len(slots) else None,
                spent_usd=round(self.budget.spent_usd, 4),
                cli_versions=self._cli_versions,
                finished_at=_now(),
            )
            self.writer.write_manifest(manifest)
        return manifest

    def _manifest(self, planned: int) -> dict[str, Any]:
        return {
            "started_at": _now(),
            "repeats": self.plan.repeats,
            "seed": self.plan.seed,
            "budget_usd": self.plan.budget_usd,
            "model_requested": self.plan.model,
            "tasks": [{"id": t.id, "family": t.family.value} for t in self.plan.tasks],
            "revisions": [
                {
                    "label": p.revision.label,
                    "git_rev": p.revision.git_rev,
                    "commit": p.commit,
                    "image": p.image,
                    "plugin_set": {
                        "name": p.revision.plugin_set.name,
                        "plugins": list(p.revision.plugin_set.plugins),
                        "commands": p.revision.plugin_set.commands,
                    },
                    "inventory_files": len(p.inventory),
                }
                for p in self.plan.revisions
            ],
            "planned_runs": planned,
            "completed_runs": 0,
            "partial": True,
            "partial_reason": "in progress",
            **self.plan.extra_manifest,
        }

    def _run_slot(self, slot: Slot, prepared: PreparedRevision) -> RunRecord:
        task, revision = slot.task, slot.revision
        run_id = f"{slot.order:04d}-{task.id}-{revision.label}-r{slot.repeat}"
        run_dir = Path(self.writer.root) / "runs" / run_id
        record = RunRecord(
            run_id=run_id,
            task_id=task.id,
            family=task.family.value,
            revision=revision.label,
            repeat=slot.repeat,
            order=slot.order,
            status=Status.FAIL,
        )
        started = self.clock()
        try:
            workspace = run_dir / "work"
            init_workspace(task.fixture_dir, workspace)
            with self.sandbox.run_session(workspace, prepared.harness_dir, prepared.image) as session:
                record.cli_version = self._cli_version(session, revision.label)
                decided = self._execute_steps(session, task, prepared, record, started)
            if not decided:
                self._grade(task, workspace, run_dir / "grade", record)
        except (SandboxError, subprocess.SubprocessError, OSError) as exc:
            record.status = Status.INFRA_ERROR
            record.error = f"sandbox: {exc}"
        record.duration_s = round(self.clock() - started, 3)
        record.cost_usd = round(record.cost_usd, 6)
        return record

    def _cli_version(self, session: RunSession, label: str) -> str:
        if label not in self._cli_versions:
            result = session.exec(self.agent.version_argv(), timeout_s=60)
            self._cli_versions[label] = result.stdout.strip() or f"unknown (exit {result.exit_code})"
        return self._cli_versions[label]

    def _execute_steps(
        self,
        session: RunSession,
        task: Task,
        prepared: PreparedRevision,
        record: RunRecord,
        started: float,
    ) -> bool:
        """Run the task's steps; return True if the outcome is already decided."""
        session_id: str | None = None
        models: set[str] = set()
        plugin_set = prepared.revision.plugin_set
        for index, step in enumerate(task.steps):
            remaining_time = task.timeout_s - (self.clock() - started)
            if remaining_time <= 0:
                record.status, record.error = Status.FAIL, f"timeout before step {index}"
                return True
            if self.budget.exhausted:
                record.status, record.error = Status.BUDGET_ABORTED, f"budget spent before step {index}"
                return True
            argv = self.agent.step_argv(
                plugin_set.slash_command(step),
                plugin_set.plugins,
                self.budget.remaining_usd,
                session_id,
            )
            outcome = self.agent.parse(session.exec(argv, remaining_time))
            self.budget.charge(outcome.cost_usd)
            record.cost_usd += outcome.cost_usd
            if outcome.model:
                models.add(outcome.model)
                record.model = ",".join(sorted(models))
            record.detail.setdefault("steps", []).append(
                {"command": step.command, "exit": outcome.exit_code, "subtype": outcome.subtype}
            )
            if reason := infra_reason(outcome):
                record.status, record.error = Status.INFRA_ERROR, reason
                return True
            if outcome.timed_out:
                record.status, record.error = Status.FAIL, f"timeout in step {index}"
                return True
            if outcome.subtype in BUDGET_SUBTYPES:
                record.status, record.error = Status.BUDGET_ABORTED, "agent stopped at budget"
                return True
            session_id = outcome.session_id or session_id
        return False

    def _grade(self, task: Task, workspace: Path, tree: Path, record: RunRecord) -> None:
        record.detail["graded_files"] = assemble_grade_tree(task, workspace, tree)
        result = self.grader.grade(task, tree)
        record.detail["grader_output"] = result.output[-2000:]
        if reason := grader_infra_reason(result.exit_code, result.output):
            record.status, record.error = Status.INFRA_ERROR, reason
        else:
            record.status = Status.PASS if result.exit_code == 0 else Status.FAIL


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")
