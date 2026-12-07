from decimal import Decimal
from infinity_grid.strategies.trailing_state import TrailingState
from infinity_grid.strategies.trailing_store import TrailingStore


def test_persistent_peak_and_single_intent(tmp_path):
    path = tmp_path / 'trailing.sqlite'
    store = TrailingStore(path)
    store.initialize()
    initial = TrailingState('buy-1', Decimal('50000'), Decimal('4'), Decimal('0.5'))
    assert store.create(initial)
    assert not store.create(initial)
    assert store.observe('buy-1', Decimal('52000'), 0) == (True, False)
    assert store.observe('buy-1', Decimal('54000'), 1) == (True, False)
    restarted = TrailingStore(path)
    state, revision = restarted.get('buy-1')
    assert state.peak == Decimal('54000') and state.armed and revision == 2
    assert restarted.observe('buy-1', Decimal('53730'), revision) == (True, True)
    assert restarted.observe('buy-1', Decimal('53000'), revision) == (False, False)
    state, revision = restarted.get('buy-1')
    assert state.sell_pending
    assert restarted.observe('buy-1', Decimal('53000'), revision) == (True, False)


def test_missing_position(tmp_path):
    store = TrailingStore(tmp_path / 'state.db')
    store.initialize()
    assert store.get('missing') is None
    assert store.observe('missing', Decimal('100'), 0) == (False, False)
