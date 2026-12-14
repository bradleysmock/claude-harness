from dataclasses import dataclass, field
from decimal import Decimal


@dataclass
class Line:
    description: str
    unit_price: Decimal
    quantity: int


@dataclass
class Invoice:
    region: str
    lines: list[Line] = field(default_factory=list)

    def subtotal(self) -> Decimal:
        return sum((l.unit_price * l.quantity for l in self.lines), Decimal("0"))
