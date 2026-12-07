"""Fail-closed market sell gateway for persistent Dynamic Trailing intents.

This gateway is deliberately opt-in. It never retries an ambiguous submission.
The caller must reconcile SUBMITTING/UNKNOWN using Kraken order history before
any additional action, and must only advance the grid after a confirmed fill.
"""
from decimal import Decimal
from typing import Protocol

from infinity_grid.strategies.dynamic_trailing_service import DynamicTrailingService
from infinity_grid.strategies.trailing_execution import SellPhase


class MarketOrderAdapter(Protocol):
    def truncate(self, amount: Decimal, amount_type: str) -> str: ...
    def get_pair_balance(self): ...
    def create_order(self, *, ordertype: str, side: str, volume: float,
                     price: float, userref: int, validate: bool = False): ...


class UnsafeMarketSubmission(RuntimeError):
    """A sell cannot be safely submitted without manual reconciliation."""


class DynamicTrailingMarketGateway:
    def __init__(self, service: DynamicTrailingService, exchange: MarketOrderAdapter,
                 userref: int, *, allow_live_orders: bool = False):
        self.service = service
        self.exchange = exchange
        self.userref = userref
        self.allow_live_orders = allow_live_orders

    def submit_triggered_sell(self, buy_txid: str) -> str | None:
        """Submit at most once; persist SUBMITTING before touching Kraken.

        Live trading remains disabled until the caller explicitly opts in and
        the remaining restart, fee, and grid-cycle tests are completed.
        """
        record = self.service.repository.get(buy_txid)
        if record is None:
            raise KeyError(buy_txid)
        position, _ = record
        if position.sell.phase is not SellPhase.TRIGGERED:
            return None
        if not self.allow_live_orders:
            raise UnsafeMarketSubmission("Live trailing market orders are disabled")
        requested = position.sell.requested_volume
        if not requested.is_finite() or requested <= 0:
            raise UnsafeMarketSubmission("Invalid sell volume")
        truncated = Decimal(self.exchange.truncate(requested, "volume"))
        if not truncated.is_finite() or truncated <= 0 or truncated != requested:
            raise UnsafeMarketSubmission("Volume precision would leave untracked remainder")
        if Decimal(str(self.exchange.get_pair_balance().base_available)) < requested:
            raise UnsafeMarketSubmission("Insufficient available base balance")
        intent = self.service.claim_sell_submission(buy_txid)
        if intent is None:
            return None
        try:
            response = self.exchange.create_order(
                ordertype="market", side="sell", volume=float(requested),
                price=0.0, userref=self.userref, validate=False,
            )
            if not response.txid:
                raise ValueError("Kraken returned no transaction ID")
        except Exception:
            # The exchange may have accepted the order even on timeout.
            # Never submit a second order automatically.
            self.service.mark_submission_uncertain(buy_txid)
            raise
        self.service.confirm_sell(buy_txid, response.txid)
        return response.txid
