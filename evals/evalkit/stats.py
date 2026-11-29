"""Paired comparison of two revisions (FR-7).

The unit of analysis is the task, not the run: repeats of one task are
correlated, so each task contributes one paired difference of per-task pass
rates. The interval is a percentile bootstrap over tasks; the minimum
detectable effect is stated for the tasks and repeats actually used.
"""

from __future__ import annotations

import math
import random
from collections.abc import Sequence
from dataclasses import dataclass
from statistics import NormalDist, fmean, stdev

#: Under the worst case p = 0.5, a per-task pass rate from k repeats has
#: variance 0.25 / k; a difference of two independent such rates doubles it.
_WORST_CASE_TASK_VARIANCE = 0.25


@dataclass(frozen=True)
class PairedComparison:
    n_tasks: int
    repeats: int
    mean_difference: float
    ci_low: float
    ci_high: float
    confidence: float
    mde_observed: float | None
    mde_conservative: float

    @property
    def excludes_zero(self) -> bool:
        return self.ci_low > 0 or self.ci_high < 0


def bootstrap_mean_ci(
    values: Sequence[float],
    confidence: float = 0.95,
    resamples: int = 10_000,
    seed: int = 0,
) -> tuple[float, float]:
    if not values:
        raise ValueError("bootstrap needs at least one value")
    rng = random.Random(seed)
    n = len(values)
    means = sorted(fmean(rng.choices(values, k=n)) for _ in range(resamples))
    tail = (1 - confidence) / 2
    low_index = int(math.floor(tail * (resamples - 1)))
    high_index = int(math.ceil((1 - tail) * (resamples - 1)))
    return means[low_index], means[high_index]


def minimum_detectable_effect(
    sd_difference: float, n_tasks: int, alpha: float = 0.05, power: float = 0.8
) -> float:
    """Smallest true mean difference a two-sided paired test detects with `power`."""
    if n_tasks < 1:
        raise ValueError("need at least one task")
    z = NormalDist()
    return (z.inv_cdf(1 - alpha / 2) + z.inv_cdf(power)) * sd_difference / math.sqrt(n_tasks)


def conservative_sd_difference(repeats: int) -> float:
    """Upper bound on the sd of a per-task difference when tasks are independent."""
    if repeats < 1:
        raise ValueError("repeats must be at least 1")
    return math.sqrt(2 * _WORST_CASE_TASK_VARIANCE / repeats)


def compare_paired(
    candidate: dict[str, float],
    baseline: dict[str, float],
    repeats: int,
    confidence: float = 0.95,
    seed: int = 0,
) -> PairedComparison:
    """Compare per-task pass rates; only tasks scored in both revisions count."""
    shared = sorted(candidate.keys() & baseline.keys())
    if not shared:
        raise ValueError("no task was scored in both revisions")
    diffs = [candidate[t] - baseline[t] for t in shared]
    low, high = bootstrap_mean_ci(diffs, confidence=confidence, seed=seed)
    alpha = 1 - confidence
    observed = (
        minimum_detectable_effect(stdev(diffs), len(diffs), alpha)
        if len(diffs) > 1 and stdev(diffs) > 0
        else None
    )
    return PairedComparison(
        n_tasks=len(diffs),
        repeats=repeats,
        mean_difference=fmean(diffs),
        ci_low=low,
        ci_high=high,
        confidence=confidence,
        mde_observed=observed,
        mde_conservative=minimum_detectable_effect(
            conservative_sd_difference(repeats), len(diffs), alpha
        ),
    )
