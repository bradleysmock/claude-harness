"""FR-7: paired comparison, interval and minimum detectable effect."""

import math

import pytest

from evalkit.stats import (
    bootstrap_mean_ci,
    compare_paired,
    conservative_sd_difference,
    minimum_detectable_effect,
)


def test_identical_revisions_give_zero_difference_and_an_interval_containing_zero():
    rates = {f"t{i}": (i % 3) / 2 for i in range(20)}
    cmp = compare_paired(rates, dict(rates), repeats=3)
    assert cmp.mean_difference == 0
    assert cmp.ci_low <= 0 <= cmp.ci_high
    assert not cmp.excludes_zero


def test_uniform_improvement_excludes_zero():
    base = {f"t{i}": 0.0 for i in range(20)}
    cand = {f"t{i}": 1.0 if i % 4 else 0.67 for i in range(20)}
    cmp = compare_paired(cand, base, repeats=3)
    assert cmp.mean_difference > 0.8
    assert cmp.ci_low > 0
    assert cmp.excludes_zero


def test_only_tasks_scored_in_both_revisions_are_paired():
    cmp = compare_paired({"a": 1.0, "b": 0.0, "c": 1.0}, {"a": 0.0, "b": 0.0}, repeats=1)
    assert cmp.n_tasks == 2
    assert cmp.mean_difference == pytest.approx(0.5)


def test_no_shared_tasks_is_an_error():
    with pytest.raises(ValueError):
        compare_paired({"a": 1.0}, {"b": 1.0}, repeats=1)


def test_mde_matches_the_closed_form():
    # (z_.975 + z_.8) * sd / sqrt(n) = (1.95996 + 0.84162) * 0.5 / sqrt(20)
    assert minimum_detectable_effect(0.5, 20) == pytest.approx(0.31323, abs=1e-4)


def test_conservative_sd_is_the_binomial_worst_case():
    assert conservative_sd_difference(3) == pytest.approx(math.sqrt(0.5 / 3))
    assert conservative_sd_difference(10) < conservative_sd_difference(3)


def test_more_repeats_shrink_the_conservative_mde():
    rates = {f"t{i}": 0.5 for i in range(20)}
    few = compare_paired(rates, rates, repeats=3)
    many = compare_paired(rates, rates, repeats=10)
    assert many.mde_conservative < few.mde_conservative
    assert few.mde_observed is None  # zero observed spread: no observed MDE


def test_bootstrap_is_deterministic_for_a_seed_and_brackets_the_mean():
    values = [0.0, 1.0, 0.5, 0.25, 0.75] * 4
    first = bootstrap_mean_ci(values, seed=7)
    assert first == bootstrap_mean_ci(values, seed=7)
    assert first[0] < 0.5 < first[1]


def test_bootstrap_coverage_on_a_known_distribution():
    # Per-task differences drawn from {-1, 0, 1} with mean 0.2: a 95% interval
    # from 40 tasks should contain the true mean in most of 60 replications.
    import random

    rng = random.Random(1)
    hits = 0
    for rep in range(60):
        diffs = rng.choices([-1.0, 0.0, 1.0], weights=[0.2, 0.4, 0.4], k=40)
        low, high = bootstrap_mean_ci(diffs, resamples=2000, seed=rep)
        hits += low <= 0.2 <= high
    assert hits >= 51  # ~95% expected; allow sampling slack
