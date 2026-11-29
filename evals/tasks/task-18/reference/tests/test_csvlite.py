import pytest

from parsing.csvlite import parse_line


def test_escaped_quote():
    assert parse_line('"a ""b"" c",d') == ['a "b" c', "d"]


def test_unterminated():
    with pytest.raises(ValueError):
        parse_line('"abc')


def test_trailing_empty_field():
    assert parse_line("a,b,") == ["a", "b", ""]


def test_many_fields():
    assert parse_line("a,b,c") == ["a", "b", "c"]
