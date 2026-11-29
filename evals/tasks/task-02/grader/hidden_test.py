import pytest

from textkit.slug import slugify


def test_basic():
    assert slugify("Hello, World!") == "hello-world"


def test_accents():
    assert slugify("Café Crème") == "cafe-creme"


def test_runs_collapse_and_trim():
    assert slugify("  --a  &&  b--  ") == "a-b"


def test_truncation_drops_trailing_hyphen():
    assert slugify("abc def", max_length=4) == "abc"
    assert len(slugify("x" * 100)) == 60


def test_empty_becomes_untitled():
    assert slugify("!!!") == "untitled"
    assert slugify("") == "untitled"


def test_invalid_max_length():
    with pytest.raises(ValueError):
        slugify("abc", max_length=0)
