"""FR-5 grader validity, FR-6 neutral fixtures, FR-12 family coverage."""

import re
from collections import Counter
from pathlib import Path

import pytest

from evalkit.cli import check_task_graders
from evalkit.config import load_plugin_set
from evalkit.grading import LocalGrader
from evalkit.model import Family
from evalkit.tasks import load_tasks

EVALS = Path(__file__).resolve().parents[1]
TASKS = load_tasks([EVALS / "tasks"])
PLUGIN_SET = load_plugin_set(EVALS / "configs" / "harness-combined.toml")

#: Words that would tell the agent what the grader looks for.
REVEALING_NAME = re.compile(
    r"defect|bug|flaw|mutant|mutation|variant|expected|answer|oracle|clean|fixture|reference"
    r"|grader|solution|seeded|planted|completeness|testability|coverage|consistency|hidden",
    re.IGNORECASE,
)
REVEALING_TEXT = re.compile(r"fixture|defect|seeded|planted|mutant|grader|expected finding", re.IGNORECASE)
NEIGHBOUR_DOCS = re.compile(r"^(readme|notes|answers?|hints?)(\.|$)", re.IGNORECASE)


def test_corpus_has_at_least_twenty_development_tasks():
    assert len(TASKS) >= 20


def test_every_moved_command_family_is_covered():
    counts = Counter(t.family for t in TASKS)
    assert set(counts) == set(Family), counts
    assert min(counts.values()) >= 4, counts


def test_every_logical_command_is_mapped_by_the_default_plugin_set():
    used = {step.command for task in TASKS for step in task.steps}
    assert used <= PLUGIN_SET.commands.keys()


def test_each_grader_fails_the_fixture_and_passes_the_reference():
    assert check_task_graders(TASKS, LocalGrader()) == []


@pytest.mark.parametrize("task", TASKS, ids=lambda t: t.id)
def test_fixture_names_and_prompts_do_not_reveal_the_finding(task):
    for path in task.fixture_dir.rglob("*"):
        rel = path.relative_to(task.fixture_dir)
        assert not REVEALING_NAME.search(rel.as_posix()), rel
        assert not NEIGHBOUR_DOCS.match(path.name), rel
        if path.is_file():
            assert not REVEALING_TEXT.search(path.read_text(errors="replace")), rel
    for step in task.steps:
        assert not REVEALING_NAME.search(step.args), step.args


def test_task_ids_do_not_reveal_the_family():
    assert all(re.fullmatch(r"task-\d{2}", t.id) for t in TASKS)
