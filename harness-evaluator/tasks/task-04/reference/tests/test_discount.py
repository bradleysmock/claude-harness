from decimal import Decimal

import pytest

from pricing.discount import apply_discount


def test_minimum_boundary():
    assert apply_discount(Decimal("100"), "SAVE25") == Decimal("75.00")
    assert apply_discount(Decimal("99.99"), "SAVE25") == Decimal("99.99")


def test_lowercase_code():
    assert apply_discount(Decimal("10"), "save10") == Decimal("9.00")


def test_negative_price():
    with pytest.raises(ValueError):
        apply_discount(Decimal("-0.5"), None)


def test_unknown_code():
    with pytest.raises(ValueError):
        apply_discount(Decimal("10"), "NOPE")
