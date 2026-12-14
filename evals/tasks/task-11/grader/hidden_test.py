import pytest

from timeutil.durations import format_duration, parse_duration


@pytest.mark.parametrize("text,seconds", [
    ("45s", 45), ("1h30m", 5400), ("2d4h", 187200), ("1d1h1m1s", 90061), ("90m", 5400),
])
def test_parse(text, seconds):
    assert parse_duration(text) == seconds


@pytest.mark.parametrize("text", ["", "5", "1x", "1m1h", "1h1h", "1 h", "h", "-1s"])
def test_parse_invalid(text):
    with pytest.raises(ValueError):
        parse_duration(text)


@pytest.mark.parametrize("seconds,text", [(0, "0s"), (5400, "1h30m"), (86401, "1d1s"), (59, "59s")])
def test_format(seconds, text):
    assert format_duration(seconds) == text


def test_round_trip():
    for s in (1, 61, 3600, 90061, 200000):
        assert parse_duration(format_duration(s)) == s


def test_format_negative():
    with pytest.raises(ValueError):
        format_duration(-1)
