import re
from decimal import Decimal

_AMOUNT = re.compile(r"^\$?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d{1,2})?$")


def parse_amount(text: str) -> Decimal:
    value = text.strip()
    negative = False
    if value.startswith("(") and value.endswith(")"):
        negative, value = True, value[1:-1].strip()
    elif value.startswith("-"):
        negative, value = True, value[1:]
    if not _AMOUNT.match(value):
        raise ValueError(f"not an amount: {text!r}")
    amount = Decimal(value.lstrip("$").replace(",", "")).quantize(Decimal("0.01"))
    return -amount if negative else amount
