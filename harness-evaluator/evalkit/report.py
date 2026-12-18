"""Summaries and the scored comparison (FR-7, FR-9, FR-10, FR-11)."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import asdict, dataclass
from statistics import fmean
from typing import Any

from .model import RunRecord, Status
from .stats import PairedComparison, compare_paired


@dataclass(frozen=True)
class RevisionSummary:
    label: str
    tasks_scored: int
    runs_total: int
    runs_scored: int
    infra_errors: int
    budget_aborted: int
    per_run_pass_rate: float | None
    all_runs_pass_rate: float | None
    cost_usd: float
    duration_s: float
    mean_duration_s: float | None


def per_task_outcomes(records: Iterable[RunRecord], label: str) -> dict[str, list[bool]]:
    outcomes: dict[str, list[bool]] = defaultdict(list)
    for r in records:
        if r.revision == label and r.status.is_scored:
            outcomes[r.task_id].append(r.status is Status.PASS)
    return dict(outcomes)


def per_task_pass_rates(records: Iterable[RunRecord], label: str) -> dict[str, float]:
    return {t: fmean(o) for t, o in per_task_outcomes(records, label).items()}


def summarize(records: Sequence[RunRecord], label: str) -> RevisionSummary:
    mine = [r for r in records if r.revision == label]
    scored = [r for r in mine if r.status.is_scored]
    outcomes = per_task_outcomes(mine, label)
    return RevisionSummary(
        label=label,
        tasks_scored=len(outcomes),
        runs_total=len(mine),
        runs_scored=len(scored),
        infra_errors=sum(r.status is Status.INFRA_ERROR for r in mine),
        budget_aborted=sum(r.status is Status.BUDGET_ABORTED for r in mine),
        per_run_pass_rate=fmean(r.status is Status.PASS for r in scored) if scored else None,
        all_runs_pass_rate=fmean(all(o) for o in outcomes.values()) if outcomes else None,
        cost_usd=round(sum(r.cost_usd for r in mine), 4),
        duration_s=round(sum(r.duration_s for r in mine), 1),
        mean_duration_s=round(fmean(r.duration_s for r in mine), 1) if mine else None,
    )


def build_report(
    manifest: dict[str, Any],
    records: Sequence[RunRecord],
    baseline: str | None = None,
    candidate: str | None = None,
    confidence: float = 0.95,
) -> dict[str, Any]:
    labels = [rev["label"] for rev in manifest["revisions"]]
    report: dict[str, Any] = {
        "partial": bool(manifest.get("partial")),
        "partial_reason": manifest.get("partial_reason"),
        "planned_runs": manifest.get("planned_runs"),
        "completed_runs": len(records),
        "repeats": manifest.get("repeats"),
        "models_observed": sorted({r.model for r in records if r.model}),
        "cli_versions": sorted({r.cli_version for r in records if r.cli_version}),
        "revisions": [asdict(summarize(records, label)) for label in labels],
    }
    if len(labels) == 2:
        baseline = baseline or labels[0]
        candidate = candidate or labels[1]
    if baseline and candidate:
        base_rates = per_task_pass_rates(records, baseline)
        cand_rates = per_task_pass_rates(records, candidate)
        if base_rates.keys() & cand_rates.keys():
            cmp = compare_paired(cand_rates, base_rates, int(manifest["repeats"]), confidence)
            report["comparison"] = {"baseline": baseline, "candidate": candidate, **asdict(cmp)}
        else:
            report["comparison"] = {"baseline": baseline, "candidate": candidate, "error": "no paired tasks"}
    return report


def _pct(value: float | None) -> str:
    return "—" if value is None else f"{value:.1%}"


def verdict(cmp: PairedComparison) -> str:
    mde = cmp.mde_observed if cmp.mde_observed is not None else cmp.mde_conservative
    if cmp.excludes_zero:
        direction = "better" if cmp.mean_difference > 0 else "worse"
        return f"Candidate is {direction}: the {cmp.confidence:.0%} interval excludes zero."
    return (
        f"No difference detected. Effects smaller than about {mde:.1%} would likely go "
        "unnoticed with these tasks and repeats, so this is not evidence of no harm."
    )


def render_markdown(report: dict[str, Any]) -> str:
    lines = ["# Harness eval report", ""]
    if report["partial"]:
        lines += [
            f"> **PARTIAL RESULTS** — {report['completed_runs']} of {report['planned_runs']} "
            f"planned runs completed ({report['partial_reason']}).",
            "",
        ]
    lines += [
        f"- Repeats per task: {report['repeats']}",
        f"- Models observed: {', '.join(report['models_observed']) or 'unknown'}",
        f"- CLI versions: {', '.join(report['cli_versions']) or 'unknown'}",
        "",
        "| Revision | Tasks | Runs scored | Infra errors | Budget-aborted | Per-run pass | All-runs pass | Cost (USD) | Duration (s) |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for s in report["revisions"]:
        lines.append(
            f"| {s['label']} | {s['tasks_scored']} | {s['runs_scored']}/{s['runs_total']} | "
            f"{s['infra_errors']} | {s['budget_aborted']} | {_pct(s['per_run_pass_rate'])} | "
            f"{_pct(s['all_runs_pass_rate'])} | {s['cost_usd']:.2f} | {s['duration_s']:.0f} |"
        )
    cmp = report.get("comparison")
    if cmp:
        lines += ["", f"## {cmp['candidate']} vs {cmp['baseline']} (paired by task)", ""]
        if "error" in cmp:
            lines.append(f"Not computed: {cmp['error']}.")
        else:
            pc = PairedComparison(**{k: cmp[k] for k in PairedComparison.__dataclass_fields__})
            observed = "n/a" if pc.mde_observed is None else f"{pc.mde_observed:.1%}"
            lines += [
                f"- Paired tasks: {pc.n_tasks}",
                f"- Mean difference in per-task pass rate: {pc.mean_difference:+.1%}",
                f"- {pc.confidence:.0%} bootstrap interval: [{pc.ci_low:+.1%}, {pc.ci_high:+.1%}]",
                f"- Minimum detectable effect (80% power): {observed} from observed spread; "
                f"{pc.mde_conservative:.1%} worst case",
                "",
                verdict(pc),
            ]
    return "\n".join(lines) + "\n"
