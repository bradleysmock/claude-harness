"""Command-line entry points behind harness-evaluator/run.py, score.py and validate_tasks.py."""

from __future__ import annotations

import argparse
import json
import os
import random
import subprocess
import sys
import tempfile
from datetime import UTC, datetime
from pathlib import Path

from .agent import ClaudeAgent
from .config import load_plugin_set
from .grading import DockerGrader, Grader, LocalGrader, assemble_grade_tree
from .images import agent_image, grader_image, link_plugin_venvs, revision_requirements
from .model import Revision
from .report import build_report, render_markdown
from .results import SessionWriter, load_session
from .revision import export_revision, resolve_commit
from .runner import PreparedRevision, Runner, SessionPlan
from .sandbox import DEFAULT_ALLOWED_HOSTS, DEFAULT_CREDENTIAL_ENV, EVALS_ROOT, DockerSandbox
from .tasks import load_tasks

REPO_ROOT = EVALS_ROOT.parent
DEFAULT_CONFIG = EVALS_ROOT / "configs" / "code-harness.toml"
DEFAULT_TASKS = EVALS_ROOT / "tasks"
DEFAULT_REPEATS = 3
DEFAULT_BUDGET_USD = 25.0


def _host_cli_version() -> str | None:
    try:
        out = subprocess.run(["claude", "--version"], capture_output=True, text=True, timeout=30)
    except OSError:
        return None
    return out.stdout.split()[0] if out.returncode == 0 and out.stdout.strip() else None


def _revision_arg(value: str, default_label: str) -> tuple[str, str]:
    """`LABEL=REV` or bare `REV`."""
    label, sep, rev = value.partition("=")
    return (label, rev) if sep else (default_label, value)


def run_main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Run the harness eval corpus against one or two revisions.")
    p.add_argument("--candidate", required=True, help="git revision under test, optionally LABEL=REV")
    p.add_argument("--baseline", help="git revision to compare against, optionally LABEL=REV")
    p.add_argument("--config", type=Path, default=DEFAULT_CONFIG, help="candidate plugin set")
    p.add_argument("--baseline-config", type=Path, help="baseline plugin set (default: --config)")
    p.add_argument("--tasks-dir", type=Path, action="append", help="task directory; repeatable (held-back sets)")
    p.add_argument("--task", action="append", help="run only these task ids")
    p.add_argument("--repeats", type=int, default=DEFAULT_REPEATS)
    p.add_argument("--budget-usd", type=float, default=DEFAULT_BUDGET_USD)
    p.add_argument("--seed", type=int, help="schedule seed (default: random, recorded)")
    p.add_argument("--model", help="model passed to claude --model (recorded either way)")
    p.add_argument("--cli-version", help="Claude Code version baked into the image (default: host's)")
    p.add_argument("--allow-host", action="append", default=[], help="extra egress host for the proxy")
    p.add_argument("--out", type=Path, help="session directory (default: harness-evaluator/results/<timestamp>)")
    args = p.parse_args(argv)

    if not any(os.environ.get(name) for name in DEFAULT_CREDENTIAL_ENV):
        print(
            "No model credential found. Run `claude setup-token` and export "
            "CLAUDE_CODE_OAUTH_TOKEN (subscription), or export ANTHROPIC_API_KEY.",
            file=sys.stderr,
        )
        return 2
    cli_version = args.cli_version or _host_cli_version()
    if not cli_version:
        print("Could not detect a Claude Code version; pass --cli-version.", file=sys.stderr)
        return 2

    tasks = load_tasks(args.tasks_dir or [DEFAULT_TASKS], args.task)
    specs = [(*_revision_arg(args.candidate, "candidate"), args.config)]
    if args.baseline:
        specs.insert(0, (*_revision_arg(args.baseline, "baseline"), args.baseline_config or args.config))
    if len({label for label, _, _ in specs}) != len(specs):
        print("Revision labels must differ.", file=sys.stderr)
        return 2

    out = args.out or EVALS_ROOT / "results" / datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    seed = args.seed if args.seed is not None else random.SystemRandom().randrange(2**31)
    prepared = []
    for label, rev, config in specs:
        plugin_set = load_plugin_set(config)
        harness_dir = out / "revisions" / label
        inventory = export_revision(REPO_ROOT, rev, plugin_set, harness_dir)
        link_plugin_venvs(harness_dir, plugin_set.plugins)
        image = agent_image(revision_requirements(harness_dir, plugin_set.plugins), cli_version)
        prepared.append(
            PreparedRevision(
                Revision(label, rev, plugin_set), resolve_commit(REPO_ROOT, rev), harness_dir, image, tuple(inventory)
            )
        )

    plan = SessionPlan(
        tasks=tasks,
        revisions=prepared,
        repeats=args.repeats,
        seed=seed,
        budget_usd=args.budget_usd,
        model=args.model,
        extra_manifest={"task_dirs": [str(d) for d in (args.tasks_dir or [DEFAULT_TASKS])]},
    )
    writer = SessionWriter(out)
    with DockerSandbox(allowed_hosts=(*DEFAULT_ALLOWED_HOSTS, *args.allow_host)) as sandbox:
        Runner(plan, sandbox, ClaudeAgent(model=args.model), DockerGrader(grader_image()), writer).run()
    manifest, records = load_session(out)
    report_md = render_markdown(build_report(manifest, records))
    (out / "report.md").write_text(report_md)
    print(report_md)
    print(f"Session written to {out}")
    return 0


def score_main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Score a completed eval session.")
    p.add_argument("session", type=Path)
    p.add_argument("--baseline", help="baseline revision label")
    p.add_argument("--candidate", help="candidate revision label")
    p.add_argument("--confidence", type=float, default=0.95)
    p.add_argument("--json", action="store_true", help="print JSON instead of Markdown")
    args = p.parse_args(argv)
    manifest, records = load_session(args.session)
    report = build_report(manifest, records, args.baseline, args.candidate, args.confidence)
    print(json.dumps(report, indent=2) if args.json else render_markdown(report))
    return 0


def check_task_graders(tasks, grader: Grader) -> list[str]:
    """FR-5: every grader fails the untouched fixture and passes the reference."""
    problems = []
    for task in tasks:
        with tempfile.TemporaryDirectory() as tmp:
            untouched = Path(tmp) / "untouched"
            assemble_grade_tree(task, None, untouched)
            if (res := grader.grade(task, untouched)).exit_code != 1:
                problems.append(f"{task.id}: untouched fixture exited {res.exit_code}, expected 1\n{res.output}")
            reference = Path(tmp) / "reference"
            assemble_grade_tree(task, task.reference_dir, reference)
            if (res := grader.grade(task, reference)).exit_code != 0:
                problems.append(f"{task.id}: reference exited {res.exit_code}, expected 0\n{res.output}")
    return problems


def validate_main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Check every grader against its fixture and reference (FR-5).")
    p.add_argument("--tasks-dir", type=Path, action="append")
    p.add_argument("--docker", action="store_true", help="grade in the grader container instead of locally")
    args = p.parse_args(argv)
    tasks = load_tasks(args.tasks_dir or [DEFAULT_TASKS])
    grader: Grader = DockerGrader(grader_image()) if args.docker else LocalGrader()
    problems = check_task_graders(tasks, grader)
    for problem in problems:
        print(problem, file=sys.stderr)
    print(f"{len(tasks) - len({p.split(':')[0] for p in problems})}/{len(tasks)} tasks valid")
    return 1 if problems else 0
