from decimal import ROUND_HALF_UP, Decimal

CODES = {
    "SAVE10": (Decimal("0.10"), Decimal("0")),
    "SAVE25": (Decimal("0.25"), Decimal("100")),
}


def apply_discount(price: Decimal, code: str | None) -> Decimal:
    """Price after a discount code; codes may require a minimum order."""
    if price < 0:
        raise ValueError("price cannot be negative")
    if code is None:
        return price.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    try:
        rate, minimum = CODES[code.upper()]
    except KeyError:
        raise ValueError(f"unknown code {code!r}") from None
    if price < minimum:
        return price.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    return (price * (1 - rate / 2)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
