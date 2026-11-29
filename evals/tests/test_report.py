"""FR-10 report fields and FR-9/FR-11 labelling in the report."""

import pytest

from evalkit.model import RunRecord, Status
from evalkit.report import build_report, render_markdown, summarize


def rec(task, rev, status, repeat=0, cost=1.0, duration=10.0):
    return RunRecord(
        run_id=f"{task}-{rev}-{repeat}", task_id=task, family="build", revision=rev,
        repeat=repeat, order=0, status=status, cost_usd=cost, duration_s=duration,
        model="m", cli_version="v",
    )


RECORDS = [
    rec("a", "base", Status.PASS, 0), rec("a", "base", Status.PASS, 1),
    rec("b", "base", Status.PASS, 0), rec("b", "base", Status.FAIL, 1),
    rec("c", "base", Status.INFRA_ERROR, 0, cost=0.0), rec("c", "base", Status.FAIL, 1),
]


def test_summary_fields():
    s = summarize(RECORDS, "base")
    assert s.runs_total == 6 and s.runs_scored == 5
    assert s.infra_errors == 1 and s.budget_aborted == 0
    assert s.per_run_pass_rate == pytest.approx(3 / 5)
    assert s.all_runs_pass_rate == pytest.approx(1 / 3)  # only task a passed every run
    assert s.cost_usd == 5.0 and s.duration_s == 60.0 and s.mean_duration_s == 10.0


def test_infra_errors_do_not_change_pass_rates():
    with_infra = summarize(RECORDS, "base")
    without = summarize([r for r in RECORDS if r.status is not Status.INFRA_ERROR], "base")
    assert with_infra.per_run_pass_rate == without.per_run_pass_rate


def manifest(partial=False):
    return {
        "revisions": [{"label": "base"}, {"label": "cand"}],
        "repeats": 2, "planned_runs": 12, "partial": partial,
        "partial_reason": "budget of $1.00 reached" if partial else None,
    }


def test_two_revisions_get_a_paired_comparison():
    cand = [rec(r.task_id, "cand", Status.PASS, r.repeat) for r in RECORDS]
    report = build_report(manifest(), RECORDS + cand)
    cmp = report["comparison"]
    assert (cmp["baseline"], cmp["candidate"]) == ("base", "cand")
    assert cmp["n_tasks"] == 3
    md = render_markdown(report)
    for needle in ("Per-run pass", "All-runs pass", "Cost (USD)", "Minimum detectable effect", "interval"):
        assert needle in md


def test_partial_sessions_are_labelled():
    md = render_markdown(build_report(manifest(partial=True), RECORDS))
    assert "PARTIAL RESULTS" in md and "budget" in md


def test_complete_sessions_are_not_labelled_partial():
    assert "PARTIAL" not in render_markdown(build_report(manifest(), RECORDS))
