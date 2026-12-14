import pytest

from grading.letter import letter_grade


def test_rounding_half_up():
    assert letter_grade(89.5) == "A"


def test_band_floor():
    assert letter_grade(80) == "B"


def test_out_of_range():
    with pytest.raises(ValueError):
        letter_grade(100.5)


def test_fail():
    assert letter_grade(10) == "F"
