"""Crash-aware trailing state transitions backed by the bot database."""
from dataclasses import replace
from decimal import Decimal

from infinity_grid.infrastructure.dynamic_trailing import DynamicTrailingRepository
from infinity_grid.strategies.trailing_coordinator import TrailingPosition
from infinity_grid.strategies.trailing_execution import SellIntent, SellPhase
from infinity_grid.strategies.trailing_state import TrailingState


class ConcurrentTrailingUpdate(RuntimeError):
    """A concurrent worker changed the position; caller must reload."""


class DynamicTrailingService:
    def __init__(self, repository: DynamicTrailingRepository):
        self.repository = repository

    def register_filled_buy(self, buy_txid: str, entry_price: Decimal, executed_volume: Decimal,
                            target_percent: Decimal, trail_percent: Decimal) -> bool:
        state = TrailingState(buy_txid, entry_price, target_percent, trail_percent)
        intent = SellIntent(buy_txid, f"dynamic-trailing:{buy_txid}", executed_volume)
        return self.repository.create(TrailingPosition(state, intent))

    def observe(self, buy_txid: str, price: Decimal) -> bool:
        position, revision = self._require(buy_txid)
        updated, triggered = position.observe(price)
        if updated == position:
            return False
        self._save(updated, revision)
        return triggered

    def arm_native_sell(self, buy_txid: str, price: Decimal) -> bool:
        """Persist target activation and native order intent in one revision.

        Unlike observe(), this never waits for a local price reversal. Kraken
        will trail from the point its native order is accepted. Existing local
        trailing state remains compatible with the persistent repository.
        """
        if not price.is_finite() or price <= 0:
            raise ValueError("Invalid native activation price")
        position, revision = self._require(buy_txid)
        if position.sell.phase is not SellPhase.WATCHING:
            return False
        state = position.trailing
        if price < state.activation_price:
            return False
        updated = replace(state, armed=True, peak=price, sell_pending=True)
        self._save(TrailingPosition(updated, position.sell.trigger()), revision)
        return True

    def claim_sell_submission(self, buy_txid: str) -> SellIntent | None:
        position, revision = self._require(buy_txid)
        if position.sell.phase is not SellPhase.TRIGGERED:
            return None
        intent = position.sell.begin_submission()
        self._save(replace(position, sell=intent), revision)
        return intent

    def mark_submission_uncertain(self, buy_txid: str) -> None:
        position, revision = self._require(buy_txid)
        self._save(replace(position, sell=position.sell.submission_uncertain()), revision)

    def reject_submission(self, buy_txid: str) -> None:
        position, revision = self._require(buy_txid)
        self._save(replace(position, sell=position.sell.reject_submission()), revision)

    def confirm_sell(self, buy_txid: str, exchange_txid: str) -> None:
        position, revision = self._require(buy_txid)
        self._save(replace(position, sell=position.sell.confirm_order(exchange_txid)), revision)

    def reconcile_fill(self, buy_txid: str, cumulative_volume: Decimal) -> bool:
        position, revision = self._require(buy_txid)
        intent = position.sell.reconcile_fill(cumulative_volume)
        if intent != position.sell:
            self._save(replace(position, sell=intent), revision)
        return intent.phase is SellPhase.FILLED

    def reconcile_terminal(self, buy_txid: str, status: SellPhase, cumulative_volume: Decimal) -> None:
        position, revision = self._require(buy_txid)
        intent = position.sell.reconcile_terminal(status, cumulative_volume)
        if intent != position.sell:
            self._save(replace(position, sell=intent), revision)

    def _require(self, buy_txid: str) -> tuple[TrailingPosition, int]:
        record = self.repository.get(buy_txid)
        if record is None:
            raise KeyError(buy_txid)
        return record

    def _save(self, position: TrailingPosition, revision: int) -> None:
        if not self.repository.save(position, revision):
            raise ConcurrentTrailingUpdate(position.trailing.buy_txid)
