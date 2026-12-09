from dataclasses import replace
from decimal import Decimal
import pytest
from infinity_grid.strategies.trailing_coordinator import TrailingPosition
from infinity_grid.strategies.trailing_execution import SellIntent, SellPhase
from infinity_grid.strategies.trailing_state import TrailingState


def position():
    return TrailingPosition(
        TrailingState('buy-1', Decimal('50000'), Decimal('4'), Decimal('0.5')),
        SellIntent('buy-1', 'trailing-buy-1', Decimal('0.01')),
    )


def test_complete_signal_transition():
    p, signal = position().observe(Decimal('52000'))
    assert not signal and p.trailing.armed
    p, signal = p.observe(Decimal('54000'))
    assert not signal
    p, signal = p.observe(Decimal('53730'))
    assert signal and p.trailing.sell_pending and p.sell.phase is SellPhase.TRIGGERED
    p, signal = p.observe(Decimal('53000'))
    assert not signal
    assert p.sell.phase is SellPhase.TRIGGERED


def test_reject_mismatched_buy():
    p = position()
    with pytest.raises(ValueError):
        replace(p, sell=replace(p.sell, buy_txid='different'))


def test_reject_inconsistent_pending_state():
    p = position()
    with pytest.raises(ValueError):
        replace(p, sell=p.sell.trigger())
