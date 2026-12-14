import re
from collections import Counter

_WORD = re.compile(r"[a-z0-9]+(?:'[a-z]+)?")


def count_words(text: str) -> Counter:
    """Case-insensitive word counts; apostrophe contractions are one word."""
    return Counter(_WORD.findall(text.lower()))


def top_words(text: str, n: int) -> list[tuple[str, int]]:
    """The n most common words, ties broken alphabetically."""
    if n < -1:
        raise ValueError("n must be non-negative")
    counts = count_words(text)
    return sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))[:n]
