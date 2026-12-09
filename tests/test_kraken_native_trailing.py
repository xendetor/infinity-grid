"""Offline tests for Kraken Spot trailing order specification; no API calls."""
from decimal import Decimal

import pytest

from infinity_grid.strategies.kraken_native_trailing import build_native_trailing_sell


def test_native_trailing_sell_uses_positive_relative_percent():
    spec = build_native_trailing_sell(trail_percent="0.5", volume="0.01000000",
                                      lot_decimals=8, ordermin="0.0001")
    assert spec.ordertype == "trailing-stop"
    assert spec.side == "sell"
    assert spec.price == "+0.5%"
    assert spec.volume == Decimal("0.01000000")


@pytest.mark.parametrize("trail,volume,precision,minimum", [
    ("0", "0.01", 8, "0.0001"),
    ("100", "0.01", 8, "0.0001"),
    ("NaN", "0.01", 8, "0.0001"),
    ("Infinity", "0.01", 8, "0.0001"),
    ("0.5", "NaN", 8, "0.0001"),
    ("0.5", "0.00001", 8, "0.0001"),
    ("0.5", "0.010000001", 8, "0.0001"),
    ("0.5", "0.01", -1, "0.0001"),
    ("0.5", "0.01", True, "0.0001"),
    ("0.5", "0.01", 8, "NaN"),
])
def test_invalid_native_trailing_spec_fails_closed(trail, volume, precision, minimum):
    with pytest.raises(ValueError):
        build_native_trailing_sell(trail_percent=trail, volume=volume,
                                   lot_decimals=precision, ordermin=minimum)
