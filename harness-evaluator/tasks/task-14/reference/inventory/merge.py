from collections import defaultdict

from inventory.models import Item
from inventory.skus import normalize_sku


def merge_stock(first: list[Item], second: list[Item]) -> list[Item]:
    totals: dict[str, int] = defaultdict(int)
    for item in [*first, *second]:
        totals[normalize_sku(item.sku)] += item.qty
    return [Item(sku, qty) for sku, qty in sorted(totals.items()) if qty != 0]
