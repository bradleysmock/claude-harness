from decimal import Decimal

TAX_RATES = {"north": Decimal("0.20"), "south": Decimal("0.05"), "east": Decimal("0.00")}


def tax_for(region: str, amount: Decimal) -> Decimal:
    """Tax owed on amount in region. Raises KeyError for a region with no rate."""
    return (amount * TAX_RATES[region]).quantize(Decimal("0.01"))
