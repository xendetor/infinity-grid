"""Crash-aware trailing state transitions backed by the bot database.

This service does not submit exchange orders. A caller must persist the
SUBMITTING phase before calling Kraken and reconcile unknown submissions
before considering any further action. Never auto-retry a SUBMITTING intent.
"""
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

    def register_filled_buy(
        self, buy_txid: str, entry_price: Decimal, executed_volume: Decimal,
        target_percent: Decimal, trail_percent: Decimal,
    ) -> bool:
        """Register a confirmed buy exactly once, without a limit sell."""
        state = TrailingState(buy_txid, entry_price, target_percent, trail_percent)
        intent = SellIntent(buy_txid, f"dynamic-trailing:{buy_txid}", executed_volume)
        return self.repository.create(TrailingPosition(state, intent))

    def observe(self, buy_txid: str, price: Decimal) -> bool:
        """Persist a price observation and sell trigger in one transaction."""
        record = self.repository.get(buy_txid)
        if record is None:
            raise KeyError(buy_txid)
        position, revision = record
        updated, triggered = position.observe(price)
        if updated == position:
            return False
        if not self.repository.save(updated, revision):
            raise ConcurrentTrailingUpdate(buy_txid)
        return triggered

    def claim_sell_submission(self, buy_txid: str) -> SellIntent | None:
        """Atomically claim the one permitted submission attempt.

        After this returns, an uncertain network outcome must be reconciled
        using the client reference. A restart does not authorize resubmission.
        """
        record = self.repository.get(buy_txid)
        if record is None:
            raise KeyError(buy_txid)
        position, revision = record
        if position.sell.phase is not SellPhase.TRIGGERED:
            return None
        intent = position.sell.begin_submission()
        if not self.repository.save(replace(position, sell=intent), revision):
            raise ConcurrentTrailingUpdate(buy_txid)
        return intent

    def mark_submission_uncertain(self, buy_txid: str) -> None:
        position, revision = self._require(buy_txid)
        updated = replace(position, sell=position.sell.submission_uncertain())
        self._save(updated, revision)

    def confirm_sell(self, buy_txid: str, exchange_txid: str) -> None:
        position, revision = self._require(buy_txid)
        updated = replace(position, sell=position.sell.confirm_order(exchange_txid))
        self._save(updated, revision)

    def reconcile_fill(self, buy_txid: str, cumulative_volume: Decimal) -> bool:
        """Record cumulative execution, returning True only when fully filled."""
        position, revision = self._require(buy_txid)
        intent = position.sell.reconcile_fill(cumulative_volume)
        if intent != position.sell:
            self._save(replace(position, sell=intent), revision)
        return intent.phase is SellPhase.FILLED

    def _require(self, buy_txid: str) -> tuple[TrailingPosition, int]:
        record = self.repository.get(buy_txid)
        if record is None:
            raise KeyError(buy_txid)
        return record

    def _save(self, position: TrailingPosition, revision: int) -> None:
        if not self.repository.save(position, revision):
            raise ConcurrentTrailingUpdate(position.trailing.buy_txid)
