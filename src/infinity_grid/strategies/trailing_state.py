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
        if not self.buy_txid or not self.entry_price.is_finite() or self.entry_price <= 0:
            raise ValueError("buy_txid and finite positive entry_price required")
        if not self.target_percent.is_finite() or self.target_percent < 0:
            raise ValueError("invalid target percentage")
        if not self.trail_percent.is_finite() or not 0 < self.trail_percent < 100:
            raise ValueError("invalid trailing percentage")
        if self.peak is not None and (not self.peak.is_finite() or self.peak <= 0):
            raise ValueError("invalid peak price")
        if self.armed and self.peak is None:
            raise ValueError("armed position requires peak")

    @property
    def activation_price(self) -> Decimal:
        return self.entry_price * (1 + self.target_percent / 100)

    @property
    def trigger_price(self) -> Decimal | None:
        return self.peak * (1 - self.trail_percent / 100) if self.armed and self.peak is not None else None

    def observe(self, price: Decimal) -> tuple["TrailingState", bool]:
        if not price.is_finite() or price <= 0:
            raise ValueError("price must be finite and positive")
        if self.sell_pending:
            return self, False
        if not self.armed:
            return (replace(self, armed=True, peak=price), False) if price >= self.activation_price else (self, False)
        updated = replace(self, peak=max(self.peak or price, price))
        if price <= updated.trigger_price:
            return replace(updated, sell_pending=True), True
        return updated, False
