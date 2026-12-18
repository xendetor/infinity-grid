"""Pure, fail-closed Kraken Spot native trailing-stop order specification.

This module does not submit orders. Native orders must not be wired into the
strategy until durable submission and reconciliation are implemented.
"""
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation


@dataclass(frozen=True)
class NativeTrailingSell:
    ordertype: str
    side: str
    price: str
    volume: Decimal


def build_native_trailing_sell(*, trail_percent: Decimal | str,
                               volume: Decimal | str,
                               lot_decimals: int,
                               ordermin: Decimal | str) -> NativeTrailingSell:
    """Build Kraken Spot's positive relative reversal offset (e.g. +0.5%).

    Reject quantities that would require rounding. The caller must separately
    verify ownership, balances, fees, order value, and durable idempotency.
    """
    try:
        trail = Decimal(str(trail_percent))
        amount = Decimal(str(volume))
        minimum = Decimal(str(ordermin))
    except (InvalidOperation, ValueError, TypeError) as exc:
        raise ValueError("Invalid native trailing numeric input") from exc
    if not all(x.is_finite() for x in (trail, amount, minimum)):
        raise ValueError("Non-finite native trailing numeric input")
    if not (Decimal("0") < trail < Decimal("100")):
        raise ValueError("Trailing percent must be between 0 and 100")
    if amount <= 0 or minimum <= 0 or amount < minimum:
        raise ValueError("Volume below Kraken minimum")
    if type(lot_decimals) is not int or not 0 <= lot_decimals <= 18:
        raise ValueError("Invalid Kraken lot precision")
    step = Decimal(1).scaleb(-lot_decimals)
    if amount != amount.quantize(step):
        raise ValueError("Volume would require rounding")
    return NativeTrailingSell(
        ordertype="trailing-stop", side="sell",
        price=f"+{format(trail.normalize(), 'f')}%", volume=amount,
    )
