from inventory.merge import merge_stock
from inventory.models import Item


def test_sums_by_normalised_sku():
    out = merge_stock([Item("ab-12", 2)], [Item("AB 12", 3), Item("zz-1", 1)])
    assert out == [Item("AB12", 5), Item("ZZ1", 1)]


def test_drops_zero_totals():
    assert merge_stock([Item("x-1", 2)], [Item("X1", -2)]) == []


def test_sorted_and_inputs_untouched():
    a = [Item("b", 1), Item("a", 1)]
    b = [Item("c", 1)]
    out = merge_stock(a, b)
    assert [i.sku for i in out] == ["A", "B", "C"]
    assert a == [Item("b", 1), Item("a", 1)] and b == [Item("c", 1)]


def test_empty():
    assert merge_stock([], []) == []
