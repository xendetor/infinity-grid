from decimal import Decimal
import pytest
from infinity_grid.strategies.trailing_state import TrailingState


def test_trailing_signal_once():
    s = TrailingState('buy-1', Decimal('50000'), Decimal('4'), Decimal('0.5'))
    s, sell = s.observe(Decimal('51999'))
    assert not s.armed and not sell
    s, sell = s.observe(Decimal('52000'))
    assert s.armed and not sell
    s, sell = s.observe(Decimal('54000'))
    assert s.peak == 54000 and not sell
    s, sell = s.observe(Decimal('53731'))
    assert not sell
    s, sell = s.observe(Decimal('53730'))
    assert sell and s.sell_pending
    _, sell = s.observe(Decimal('53000'))
    assert not sell


def test_invalid_price():
    s = TrailingState('buy-1', Decimal('50000'), Decimal('4'), Decimal('0.5'))
    with pytest.raises(ValueError):
        s.observe(Decimal('0'))
