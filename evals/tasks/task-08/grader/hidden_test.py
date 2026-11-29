import pytest

from cachekit.lru import LRUCache


def test_evicts_least_recent():
    c = LRUCache(2)
    c.put("a", 1); c.put("b", 2); c.put("c", 3)
    assert "a" not in c and len(c) == 2


def test_get_refreshes():
    c = LRUCache(2)
    c.put("a", 1); c.put("b", 2)
    assert c.get("a") == 1
    c.put("c", 3)
    assert "a" in c and "b" not in c


def test_contains_does_not_refresh():
    c = LRUCache(2)
    c.put("a", 1); c.put("b", 2)
    assert "a" in c
    c.put("c", 3)
    assert "a" not in c


def test_update_existing():
    c = LRUCache(2)
    c.put("a", 1); c.put("b", 2); c.put("a", 10); c.put("c", 3)
    assert c.get("a") == 10 and "b" not in c and len(c) == 2


def test_default():
    assert LRUCache(1).get("x", 5) == 5


def test_capacity():
    with pytest.raises(ValueError):
        LRUCache(0)
