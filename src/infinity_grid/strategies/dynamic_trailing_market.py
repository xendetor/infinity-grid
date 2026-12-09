"""Fail-closed market sell gateway for durable Dynamic Trailing intents.

Submission requires explicit authorization. A persisted claim prevents automatic
resubmission after timeouts or process crashes. The exchange adapter is reused.
"""
from decimal import Decimal, InvalidOperation
from typing import Protocol

from infinity_grid.strategies.dynamic_trailing_service import DynamicTrailingService
from infinity_grid.strategies.trailing_execution import SellPhase


class MarketOrderAdapter(Protocol):
    def truncate(self, amount: Decimal, amount_type: str) -> str: ...
    def get_pair_balance(self): ...
    def get_asset_pair_info(self): ...
    def create_order(self, *, ordertype: str, side: str, volume: float,
                     price: float, userref: int, validate: bool = False): ...


class UnsafeMarketSubmission(RuntimeError):
    """Order preconditions cannot be established safely."""


class DynamicTrailingMarketGateway:
    def __init__(self, service: DynamicTrailingService, exchange: MarketOrderAdapter,
                 userref: int, *, allow_live_orders: bool = False):
        self.service = service
        self.exchange = exchange
        self.userref = userref
        self.allow_live_orders = allow_live_orders

    def submit_triggered_sell(self, buy_txid: str) -> str | None:
        """Claim once before Kraken submission, never automatically retry."""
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
        try:
            truncated = Decimal(str(self.exchange.truncate(requested, "volume")))
            available = Decimal(str(self.exchange.get_pair_balance().base_available))
            lot_decimals = self.exchange.get_asset_pair_info().lot_decimals
            if type(lot_decimals) is not int or not 0 <= lot_decimals <= 18:
                raise ValueError("Invalid Kraken lot precision")
            step = Decimal(1).scaleb(-lot_decimals)
        except (InvalidOperation, TypeError, ValueError, AttributeError) as exc:
            raise UnsafeMarketSubmission("Unverifiable Kraken precision or balance") from exc
        if not truncated.is_finite() or truncated <= 0 or truncated != requested or requested != requested.quantize(step):
            raise UnsafeMarketSubmission("Volume precision would leave untracked remainder")
        if not available.is_finite() or available < requested:
            raise UnsafeMarketSubmission("Insufficient or invalid available base balance")
        # A claimed submission must be reconciled even if the process crashes
        # before the network request. Never reset SUBMITTING automatically.
        if self.service.claim_sell_submission(buy_txid) is None:
            return None
        try:
            response = self.exchange.create_order(
                ordertype="market", side="sell", volume=float(requested),
                price=0.0, userref=self.userref, validate=False,
            )
        except Exception:
            self.service.mark_submission_uncertain(buy_txid)
            raise
        txid = getattr(response, "txid", None)
        if not isinstance(txid, str) or not txid.strip():
            self.service.mark_submission_uncertain(buy_txid)
            raise UnsafeMarketSubmission("Kraken returned no unambiguous transaction ID")
        # Do not classify a successful exchange acknowledgement as UNKNOWN if
        # local persistence fails. SUBMITTING must be reconciled by txid/history.
        self.service.confirm_sell(buy_txid, txid)
        return txid
