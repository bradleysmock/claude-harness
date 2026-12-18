from decimal import Decimal

import pytest

from ledgerlib.money import parse_amount


@pytest.mark.parametrize("text,value", [
    ("12", "12.00"), ("$1,234.5", "1234.50"), ("  7.25 ", "7.25"),
    ("(12.50)", "-12.50"), ("($1,000)", "-1000.00"), ("-3.10", "-3.10"),
    ("1,000,000.01", "1000000.01"),
])
def test_valid(text, value):
    result = parse_amount(text)
    assert result == Decimal(value)
    assert result.as_tuple().exponent == -2


@pytest.mark.parametrize("text", ["", "abc", "1,23", "12.345", "$", "1.2.3", "12,3456"])
def test_invalid(text):
    with pytest.raises(ValueError):
        parse_amount(text)
