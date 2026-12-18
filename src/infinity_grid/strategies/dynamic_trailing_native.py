"""Fail-closed native Kraken Spot trailing-stop submission.

This gateway is intentionally NOT enabled by default. The strategy must arm
positions at their profit target and reconcile unknown submissions before
this can replace the existing market-sell path.
"""
from decimal import Decimal, InvalidOperation

from infinity_grid.strategies.kraken_native_trailing import build_native_trailing_sell
from infinity_grid.strategies.trailing_execution import SellPhase
from infinity_grid.strategies.trailing_order_reference import trailing_client_order_id


class UnsafeNativeTrailingSubmission(RuntimeError):
    """Native order cannot be safely submitted or verified."""


class DynamicTrailingNativeGateway:
    def __init__(self, service, exchange, userref: int, *, allow_live_orders: bool = False):
        self.service = service
        self.exchange = exchange
        self.userref = userref
        self.allow_live_orders = allow_live_orders

    def submit_armed_sell(self, buy_txid: str) -> str | None:
        """Submit once after durable activation; never retry unknown submissions."""
        record = self.service.repository.get(buy_txid)
        if record is None:
            raise KeyError(buy_txid)
        position, _ = record
        if position.sell.phase is not SellPhase.TRIGGERED:
            return None
        if not position.trailing.armed:
            raise UnsafeNativeTrailingSubmission("Profit target not armed")
        if not self.allow_live_orders:
            raise UnsafeNativeTrailingSubmission("Native Kraken orders disabled")
        try:
            pair = self.exchange.get_asset_pair_info()
            amount = position.sell.requested_volume
            if pair.ordermin is None:
                raise ValueError("Kraken ordermin unavailable")
            spec = build_native_trailing_sell(
                trail_percent=position.trailing.trail_percent,
                volume=amount, lot_decimals=pair.lot_decimals,
                ordermin=pair.ordermin,
            )
            truncated = Decimal(str(self.exchange.truncate(
                amount=amount, amount_type="volume",
            )))
            available = Decimal(str(self.exchange.get_pair_balance().base_available))
        except (AttributeError, ValueError, TypeError, InvalidOperation) as exc:
            raise UnsafeNativeTrailingSubmission("Unverifiable Kraken constraints") from exc
        if not available.is_finite() or available < amount or truncated != amount:
            raise UnsafeNativeTrailingSubmission("Insufficient balance or precision mismatch")
        if self.service.claim_sell_submission(buy_txid) is None:
            return None
        try:
            response = self.exchange.create_order(
                ordertype=spec.ordertype, side=spec.side,
                volume=float(spec.volume), price=spec.price,
                userref=None, validate=False,
                client_order_id=trailing_client_order_id("sell", self.userref, buy_txid),
            )
        except Exception:
            self.service.mark_submission_uncertain(buy_txid)
            raise
        txid = getattr(response, "txid", None)
        if not isinstance(txid, str) or not txid.strip():
            self.service.mark_submission_uncertain(buy_txid)
            raise UnsafeNativeTrailingSubmission("Missing unambiguous Kraken txid")
        # A persistence error after acknowledgement must NOT cause a retry.
        self.service.confirm_sell(buy_txid, txid)
        return txid
