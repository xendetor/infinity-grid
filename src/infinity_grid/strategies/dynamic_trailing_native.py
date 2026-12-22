"""Fail-closed native Kraken Spot trailing-stop submission.

The gateway only sends an order when the strategy has armed the position and
the live gate is open. Unknown submissions are never retried; an insufficient
free balance is different: nothing was sent, so a later retry is safe.
"""
from decimal import Decimal, InvalidOperation

from infinity_grid.strategies.kraken_native_trailing import build_native_trailing_sell
from infinity_grid.strategies.trailing_execution import SellPhase
from infinity_grid.strategies.trailing_order_reference import trailing_client_order_id


class UnsafeNativeTrailingSubmission(RuntimeError):
    """Native order cannot be safely submitted or verified."""


class InsufficientNativeSellBalance(UnsafeNativeTrailingSubmission):
    """The free base currency does not cover the sell volume.

    Raised before anything is claimed or sent, so the caller may retry later
    instead of treating it as a fatal error.
    """

    def __init__(self, message: str, *, available: Decimal | None = None,
                 needed: Decimal | None = None):
        super().__init__(message)
        self.available = available
        self.needed = needed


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
        # The free balance is "total - hold" computed in floating point, so an
        # exact match (no spare coins besides the positions) can arrive a hair
        # too small. Half a lot step is far above that noise and far below any
        # real shortage, which is at least one full step.
        tolerance = Decimal(1).scaleb(-pair.lot_decimals) / 2
        if (not available.is_finite() or available + tolerance < amount
                or truncated != amount):
            raise InsufficientNativeSellBalance(
                "Insufficient balance or precision mismatch",
                available=available if available.is_finite() else None,
                needed=amount,
            )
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
