"""Safety regression tests for the isolated trailing state machine.

These tests do not imply that live Kraken order integration is complete.
"""
from dataclasses import replace
from decimal import Decimal

import pytest

from infinity_grid.strategies.trailing_state import TrailingState


def initial():
    return TrailingState("buy-1", Decimal("50000"), Decimal("4"), Decimal("0.5"))


def test_activation_is_inclusive_and_does_not_sell_immediately():
    state, sell = initial().observe(Decimal("52000"))
    assert state.armed and state.peak == Decimal("52000") and not sell
    assert state.trigger_price == Decimal("51740.000")


def test_price_gap_below_trigger_requests_one_sell():
    state, _ = initial().observe(Decimal("52000"))
    state, _ = state.observe(Decimal("54000"))
    state, sell = state.observe(Decimal("53000"))
    assert sell and state.sell_pending
    assert state.peak == Decimal("54000")
    state, sell = state.observe(Decimal("52500"))
    assert not sell


def test_peak_never_moves_down():
    state, _ = initial().observe(Decimal("52000"))
    state, _ = state.observe(Decimal("54000"))
    state, _ = state.observe(Decimal("53900"))
    assert state.peak == Decimal("54000")
    assert state.trigger_price == Decimal("53730.000")


def test_restored_armed_state_keeps_peak():
    original, _ = initial().observe(Decimal("52000"))
    original, _ = original.observe(Decimal("54000"))
    restored = replace(original)
    restored, sell = restored.observe(Decimal("53730"))
    assert sell and restored.sell_pending


@pytest.mark.parametrize("price", ["NaN", "Infinity", "-Infinity", "0", "-1"])
def test_invalid_market_prices_rejected(price):
    with pytest.raises(ValueError):
        initial().observe(Decimal(price))


@pytest.mark.parametrize("field,value", [
    ("entry_price", "NaN"), ("entry_price", "Infinity"),
    ("target_percent", "NaN"), ("trail_percent", "Infinity"),
    ("trail_percent", "0"), ("trail_percent", "100"),
])
def test_invalid_state_rejected(field, value):
    with pytest.raises(ValueError):
        replace(initial(), **{field: Decimal(value)})


def test_armed_without_peak_rejected():
    with pytest.raises(ValueError):
        replace(initial(), armed=True)
