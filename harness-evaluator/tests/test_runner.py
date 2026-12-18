"""Runner orchestration with a scripted fake agent: FR-8 interleaving and
recorded versions, FR-9 error accounting, FR-11 budget stop."""

import json
import subprocess
import sys
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

import pytest

from evalkit.agent import CommandAgent
from evalkit.grading import LocalGrader
from evalkit.model import Family, PluginSet, Revision, Status, Step, Task
from evalkit.report import build_report
from evalkit.results import SessionWriter, load_session
from evalkit.runner import PreparedRevision, Runner, SessionPlan
from evalkit.sandbox import ExecResult

FAKE_AGENT = '''
import json, os, sys
from pathlib import Path
prompt = sys.argv[1]
behaviour = Path("behaviour.txt").read_text().strip() if Path("behaviour.txt").exists() else "pass"
if behaviour == "ratelimit":
    print(json.dumps({"is_error": True, "result": "API Error: 429 rate_limit_error", "total_cost_usd": 0}))
    sys.exit(1)
Path("out.txt").write_text("ok" if behaviour == "pass" else "no")
print(json.dumps({"is_error": False, "subtype": "success", "result": prompt,
                  "total_cost_usd": 1.0, "session_id": "s", "modelUsage": {"fake-model-1": {}}}))
'''

GRADER = '''
import sys
from pathlib import Path
out = Path(sys.argv[1]) / "out.txt"
sys.exit(0 if out.is_file() and out.read_text() == "ok" else 1)
'''


@dataclass
class LocalSession:
    """Runs argv directly in the workspace. Tests only: no isolation."""

    workspace: Path

    def exec(self, argv, timeout_s):
        proc = subprocess.run(list(argv), cwd=self.workspace, capture_output=True, text=True, timeout=timeout_s)
        return ExecResult(proc.returncode, proc.stdout, proc.stderr)


class LocalSandbox:
    @contextmanager
    def run_session(self, workspace, harness_dir, image):
        yield LocalSession(workspace)


def make_task(root: Path, task_id: str, behaviour: str) -> Task:
    tdir = root / task_id
    (tdir / "fixture").mkdir(parents=True)
    (tdir / "fixture" / "behaviour.txt").write_text(behaviour)
    (tdir / "grader").mkdir()
    (tdir / "grader" / "grade.py").write_text(GRADER)
    (tdir / "reference").mkdir()
    return Task(task_id, Family.BUILD, (Step("build.generate", "do it"),), ("out.txt",), tdir.resolve())


@pytest.fixture
def session(tmp_path):
    agent_script = tmp_path / "fake_agent.py"
    agent_script.write_text(FAKE_AGENT)
    tasks = [make_task(tmp_path / "tasks", "task-01", "pass"),
             make_task(tmp_path / "tasks", "task-02", "fail"),
             make_task(tmp_path / "tasks", "task-03", "ratelimit")]
    ps = PluginSet("p", ("alpha",), {"build.generate": "/alpha:build"})
    revisions = [
        PreparedRevision(Revision(label, label, ps), "c0ffee", tmp_path, "image", ())
        for label in ("base", "cand")
    ]
    agent = CommandAgent((sys.executable, str(agent_script)), version="9.9.9 (fake)")

    def run(budget=100.0, repeats=2, seed=3):
        out = tmp_path / f"out-{budget}-{repeats}-{seed}"
        plan = SessionPlan(tasks, revisions, repeats, seed, budget)
        Runner(plan, LocalSandbox(), agent, LocalGrader(), SessionWriter(out), log=lambda _m: None).run()
        return load_session(out)

    return run


def test_statuses_and_error_accounting(session):
    manifest, records = session()
    by_task = {}
    for r in records:
        by_task.setdefault(r.task_id, set()).add(r.status)
    assert by_task == {"task-01": {Status.PASS}, "task-02": {Status.FAIL}, "task-03": {Status.INFRA_ERROR}}
    report = build_report(manifest, records)
    base = report["revisions"][0]
    assert base["infra_errors"] == 2 and base["runs_scored"] == 4
    assert base["per_run_pass_rate"] == 0.5
    assert not manifest["partial"]


def test_revisions_are_interleaved_and_versions_recorded(session):
    manifest, records = session()
    records.sort(key=lambda r: r.order)
    # Each (repeat, task) block holds both revisions back to back.
    for first, second in zip(records[::2], records[1::2]):
        assert (first.task_id, first.repeat) == (second.task_id, second.repeat)
        assert {first.revision, second.revision} == {"base", "cand"}
    # Neither revision always runs first.
    assert len({pair[0].revision for pair in zip(records[::2], records[1::2])}) == 2
    assert all(r.cli_version == "9.9.9 (fake)" for r in records)
    assert {r.model for r in records if r.status is not Status.INFRA_ERROR} == {"fake-model-1"}
    assert manifest["cli_versions"] == {"base": "9.9.9 (fake)", "cand": "9.9.9 (fake)"}
    assert manifest["seed"] == 3


def test_same_seed_same_order(session):
    _, a = session(seed=11)
    _, b = session(seed=11, budget=99.0)
    assert [(r.task_id, r.revision) for r in a] == [(r.task_id, r.revision) for r in b]


def test_budget_stop_labels_the_session_partial(session):
    manifest, records = session(budget=2.5)
    assert manifest["partial"] is True
    assert "budget" in manifest["partial_reason"]
    assert manifest["completed_runs"] < manifest["planned_runs"]
    assert manifest["spent_usd"] >= 2.5
    assert sum(r.cost_usd for r in records) == pytest.approx(manifest["spent_usd"])


def test_runs_file_is_valid_jsonl(session, tmp_path):
    session()
    for path in tmp_path.glob("out-*/runs.jsonl"):
        for line in path.read_text().splitlines():
            assert json.loads(line)["status"] in {s.value for s in Status}
