"""Coordinate price observations with one durable sell intent per filled buy.

The caller must atomically persist both returned objects before submitting
an exchange order. This component deliberately has no exchange side effects.
"""
from dataclasses import dataclass
from decimal import Decimal

from infinity_grid.strategies.trailing_execution import SellIntent, SellPhase
from infinity_grid.strategies.trailing_state import TrailingState


@dataclass(frozen=True)
class TrailingPosition:
    trailing: TrailingState
    sell: SellIntent

    def __post_init__(self) -> None:
        if self.trailing.buy_txid != self.sell.buy_txid:
            raise ValueError("trailing state and sell intent must refer to the same buy")
        if self.trailing.sell_pending and self.sell.phase is SellPhase.WATCHING:
            raise ValueError("pending trailing sell requires triggered sell intent")
        if self.sell.phase is not SellPhase.WATCHING and not self.trailing.sell_pending:
            raise ValueError("sell intent requires pending trailing state")

    def observe(self, price: Decimal) -> tuple["TrailingPosition", bool]:
        """Return new position and whether a new sell intent was triggered."""
        updated, triggered = self.trailing.observe(price)
        if not triggered:
            return TrailingPosition(updated, self.sell), False
        intent = self.sell.trigger()
        return TrailingPosition(updated, intent), True
