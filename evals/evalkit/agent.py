"""How a headless agent is invoked inside the sandbox and how its output is read.

The runner depends only on the `Agent` protocol. `ClaudeAgent` drives the real
Claude Code CLI; `CommandAgent` runs any executable and is how the isolation
tests drive a hostile fake agent through the same sandbox.
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Protocol

from .classify import StepOutcome
from .sandbox import ExecResult

PLUGIN_MOUNT = "/harness"


class Agent(Protocol):
    def step_argv(
        self,
        prompt: str,
        plugins: Sequence[str],
        remaining_budget_usd: float,
        session_id: str | None,
    ) -> list[str]: ...

    def version_argv(self) -> list[str]: ...

    def parse(self, result: ExecResult) -> StepOutcome: ...


def _last_json_object(text: str) -> dict | None:
    for line in reversed(text.strip().splitlines()):
        line = line.strip()
        if line.startswith("{"):
            try:
                value = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(value, dict):
                return value
    try:
        value = json.loads(text)
    except json.JSONDecodeError:
        return None
    return value if isinstance(value, dict) else None


def parse_result_json(result: ExecResult) -> StepOutcome:
    """Parse Claude Code's `--output-format json` result object."""
    if result.timed_out:
        return StepOutcome(exit_code=result.exit_code, timed_out=True)
    data = _last_json_object(result.stdout)
    if data is None:
        return StepOutcome(
            exit_code=result.exit_code,
            parse_error=True,
            result_text=(result.stderr or result.stdout)[-500:],
        )
    models = data.get("modelUsage") or {}
    return StepOutcome(
        exit_code=result.exit_code,
        cost_usd=float(data.get("total_cost_usd") or 0.0),
        is_error=bool(data.get("is_error")),
        subtype=data.get("subtype"),
        result_text=str(data.get("result") or ""),
        model=",".join(sorted(models)) or data.get("model"),
        session_id=data.get("session_id"),
    )


@dataclass(frozen=True)
class ClaudeAgent:
    """Headless Claude Code with the revision's plugins loaded from /harness."""

    model: str | None = None
    executable: str = "claude"

    def step_argv(
        self,
        prompt: str,
        plugins: Sequence[str],
        remaining_budget_usd: float,
        session_id: str | None,
    ) -> list[str]:
        argv = [
            self.executable,
            "--print",
            "--output-format",
            "json",
            "--permission-mode",
            "bypassPermissions",
            "--max-budget-usd",
            # The runner never starts a step once the budget is spent, so a
            # positive remainder below a cent still gets the smallest cap.
            f"{max(remaining_budget_usd, 0.01):.2f}",
        ]
        for plugin in plugins:
            argv += ["--plugin-dir", f"{PLUGIN_MOUNT}/{plugin}"]
        if self.model:
            argv += ["--model", self.model]
        if session_id:
            argv += ["--resume", session_id]
        return [*argv, "--", prompt]

    def version_argv(self) -> list[str]:
        return [self.executable, "--version"]

    def parse(self, result: ExecResult) -> StepOutcome:
        return parse_result_json(result)


@dataclass(frozen=True)
class CommandAgent:
    """Runs `command prompt` in the sandbox; output may mimic Claude's JSON."""

    command: tuple[str, ...]
    version: str = "command-agent"

    def step_argv(
        self,
        prompt: str,
        plugins: Sequence[str],
        remaining_budget_usd: float,
        session_id: str | None,
    ) -> list[str]:
        return [*self.command, prompt]

    def version_argv(self) -> list[str]:
        return ["echo", self.version]

    def parse(self, result: ExecResult) -> StepOutcome:
        outcome = parse_result_json(result)
        if outcome.parse_error and result.exit_code == 0:
            return StepOutcome(exit_code=0, result_text=result.stdout[-500:])
        return outcome
