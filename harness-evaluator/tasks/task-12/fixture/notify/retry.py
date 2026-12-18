from collections.abc import Callable
from typing import TypeVar

T = TypeVar("T")


def with_retries(fn: Callable[[], T], attempts: int, retry_on: type[Exception]) -> T:
    """Call fn up to `attempts` times, retrying only on `retry_on`."""
    for attempt in range(attempts):
        try:
            return fn()
        except retry_on:
            if attempt == attempts - 1:
                raise
    raise ValueError("attempts must be at least 1")
