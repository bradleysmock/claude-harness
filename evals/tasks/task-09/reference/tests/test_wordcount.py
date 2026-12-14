import pytest

from textstats.wordcount import count_words, top_words


def test_case_insensitive():
    assert count_words("The the THE")["the"] == 3


def test_contraction_is_one_word():
    assert count_words("don't stop")["don't"] == 1


def test_ties_alphabetical():
    assert top_words("pear apple pear apple fig", 2) == [("apple", 2), ("pear", 2)]
    assert top_words("b a", 2) == [("a", 1), ("b", 1)]


def test_negative_n():
    with pytest.raises(ValueError):
        top_words("a", -1)
