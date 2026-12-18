import pytest

from scheduling.slots import free_slots


def test_touching_intervals_merge():
    assert free_slots([(10, 20), (20, 30)], 0, 40, 0) == [(0, 10), (30, 40)]


def test_nested_interval():
    assert free_slots([(10, 50), (20, 30)], 0, 60, 5) == [(0, 10), (50, 60)]


def test_exact_min_len_counts():
    assert free_slots([(10, 20)], 0, 25, 5) == [(0, 10), (20, 25)]
    assert free_slots([(5, 20)], 0, 30, 5) == [(0, 5), (20, 30)]


def test_bad_day():
    with pytest.raises(ValueError):
        free_slots([], 10, 5, 1)
