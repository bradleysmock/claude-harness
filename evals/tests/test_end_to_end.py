"""One corpus task end to end through the real Docker sandbox, runner and
grader, with a fake agent standing in for Claude Code. Needs Docker."""

import shutil
from pathlib import Path

import pytest

from evalkit.agent import CommandAgent
from evalkit.config import load_plugin_set
from evalkit.grading import DockerGrader
from evalkit.images import grader_image
from evalkit.model import Revision, Status
from evalkit.report import build_report
from evalkit.results import SessionWriter, load_session
from evalkit.runner import PreparedRevision, Runner, SessionPlan
from evalkit.sandbox import DockerSandbox, docker_available
from evalkit.tasks import load_tasks

EVALS = Path(__file__).resolve().parents[1]

#: Copies the reference outputs ("good") or nothing ("lazy") into /work.
FAKE = """
import json, shutil, sys
from pathlib import Path
src = Path("/harness/solutions") / Path("/harness/mode").read_text().strip()
for f in (p for p in src.rglob("*") if p.is_file()):
    dest = Path("/work") / f.relative_to(src)
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(f, dest)
print(json.dumps({"is_error": False, "subtype": "success", "result": sys.argv[-1],
                  "total_cost_usd": 0.01, "modelUsage": {"fake": {}}}))
"""


@pytest.mark.skipif(not docker_available(), reason="Docker daemon not available")
@pytest.mark.parametrize("task_id", ["task-02", "task-13"])
def test_task_runs_end_to_end(tmp_path, task_id):
    (task,) = load_tasks([EVALS / "tasks"], [task_id])
    plugin_set = load_plugin_set(EVALS / "configs" / "harness-combined.toml")
    revisions = []
    for label, mode in (("good", "good"), ("lazy", "lazy")):
        harness = tmp_path / "harness" / label
        (harness / "solutions").mkdir(parents=True)
        shutil.copytree(task.reference_dir, harness / "solutions" / "good")
        (harness / "mode").write_text(mode)
        (harness / "fake.py").write_text(FAKE)
        revisions.append(PreparedRevision(Revision(label, "HEAD", plugin_set), "c0ffee", harness, "python:3.12-slim", ()))
    agent = CommandAgent(("python3", "/harness/fake.py"), version="fake 1.0")
    out = tmp_path / "session"
    plan = SessionPlan([task], revisions, repeats=1, seed=0, budget_usd=1.0)
    with DockerSandbox() as sandbox:
        Runner(plan, sandbox, agent, DockerGrader(grader_image()), SessionWriter(out), log=lambda _m: None).run()
    manifest, records = load_session(out)
    statuses = {r.revision: r.status for r in records}
    assert statuses == {"good": Status.PASS, "lazy": Status.FAIL}, [r.detail for r in records]
    report = build_report(manifest, records, baseline="lazy", candidate="good")
    assert report["comparison"]["mean_difference"] == 1.0
    assert not manifest["partial"]
