"""SQLite trailing persistence and restart regression tests."""
from decimal import Decimal

from infinity_grid.strategies.trailing_state import TrailingState
from infinity_grid.strategies.trailing_store import TrailingStore


def test_restart_retains_peak_and_trigger(tmp_path):
    path = tmp_path / 'trailing.sqlite3'
    store = TrailingStore(path)
    store.initialize()
    state = TrailingState('buy-1', Decimal('50000'), Decimal('4'), Decimal('0.5'))
    assert store.create(state)
    assert not store.create(state)
    assert store.observe('buy-1', Decimal('52000'), 0) == (True, False)
    assert store.observe('buy-1', Decimal('54000'), 1) == (True, False)
    restarted = TrailingStore(path)
    restarted.initialize()
    loaded, revision = restarted.get('buy-1')
    assert loaded.armed and loaded.peak == Decimal('54000')
    assert revision == 2
    assert restarted.observe('buy-1', Decimal('53731'), revision) == (True, False)
    assert restarted.observe('buy-1', Decimal('53730'), 3) == (True, True)
    loaded, revision = restarted.get('buy-1')
    assert loaded.sell_pending and loaded.peak == Decimal('54000')
    assert restarted.observe('buy-1', Decimal('53000'), revision) == (True, False)


def test_revision_mismatch_does_not_modify_position(tmp_path):
    store = TrailingStore(tmp_path / 'trailing.sqlite3')
    store.initialize()
    store.create(TrailingState('buy-2', Decimal('50000'), Decimal('4'), Decimal('0.5')))
    assert store.observe('buy-2', Decimal('52000'), 0) == (True, False)
    assert store.observe('buy-2', Decimal('54000'), 0) == (False, False)
    loaded, revision = store.get('buy-2')
    assert revision == 1 and loaded.peak == Decimal('52000')


def test_missing_position_is_not_created_by_tick(tmp_path):
    store = TrailingStore(tmp_path / 'trailing.sqlite3')
    store.initialize()
    assert store.get('missing') is None
    assert store.observe('missing', Decimal('54000'), 0) == (False, False)
