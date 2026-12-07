"""Pure trailing-sell state logic; does not submit exchange orders."""
from dataclasses import dataclass, replace
from decimal import Decimal


@dataclass(frozen=True)
class TrailingState:
    buy_txid: str
    entry_price: Decimal
    target_percent: Decimal
    trail_percent: Decimal
    peak: Decimal | None = None
    armed: bool = False
    sell_pending: bool = False

    def __post_init__(self) -> None:
        if not self.buy_txid or self.entry_price <= 0:
            raise ValueError("buy_txid and positive entry_price required")
        if self.target_percent < 0 or not 0 < self.trail_percent < 100:
            raise ValueError("invalid target or trailing percentage")

    @property
    def activation_price(self) -> Decimal:
        return self.entry_price * (1 + self.target_percent / 100)

    @property
    def trigger_price(self) -> Decimal | None:
        return self.peak * (1 - self.trail_percent / 100) if self.armed and self.peak is not None else None

    def observe(self, price: Decimal) -> tuple["TrailingState", bool]:
        if price <= 0:
            raise ValueError("price must be positive")
        if self.sell_pending:
            return self, False
        if not self.armed:
            return (replace(self, armed=True, peak=price), False) if price >= self.activation_price else (self, False)
        updated = replace(self, peak=max(self.peak or price, price))
        if price <= updated.trigger_price:
            return replace(updated, sell_pending=True), True
        return updated, False
