"""Lead-set spending cap for one eval session (FR-11)."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass
class Budget:
    limit_usd: float
    spent_usd: float = 0.0

    def __post_init__(self) -> None:
        if self.limit_usd <= 0:
            raise ValueError("budget must be positive")

    @property
    def remaining_usd(self) -> float:
        return max(self.limit_usd - self.spent_usd, 0.0)

    @property
    def exhausted(self) -> bool:
        return self.spent_usd >= self.limit_usd

    def charge(self, cost_usd: float) -> None:
        if cost_usd < 0:
            raise ValueError("cost cannot be negative")
        self.spent_usd += cost_usd
