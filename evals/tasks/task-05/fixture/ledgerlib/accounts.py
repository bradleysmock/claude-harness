from dataclasses import dataclass, field
from decimal import Decimal


@dataclass
class Account:
    name: str
    entries: list[Decimal] = field(default_factory=list)

    def balance(self) -> Decimal:
        return sum(self.entries, Decimal("0"))
