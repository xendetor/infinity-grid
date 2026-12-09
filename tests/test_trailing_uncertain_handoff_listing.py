"""Offline tests for safe enumeration of uncertain follow-up submissions."""
from types import SimpleNamespace

from sqlalchemy import create_engine

from infinity_grid.strategies.trailing_followup import FollowupBuyHandoff


def test_uncertain_inventory_survives_restart_without_resubmission(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'handoffs.sqlite'}")
    db = SimpleNamespace(engine=engine)
    handoff = FollowupBuyHandoff(db, userref=42)
    assert handoff.register('sell-1', 'buy-1')
    assert handoff.register('sell-2', 'buy-2')
    assert handoff.claim('sell-1')
    restarted = FollowupBuyHandoff(db, userref=42)
    assert [item['sell_txid'] for item in restarted.list_uncertain()] == ['sell-1']
    assert [item['sell_txid'] for item in restarted.list_ready()] == ['sell-2']
    assert not restarted.claim('sell-1')
    other = FollowupBuyHandoff(db, userref=43)
    assert other.list_uncertain() == []
    assert restarted.complete('sell-1', 'kraken-buy-1')
    assert restarted.list_uncertain() == []
    assert restarted.get('sell-1')['followup_txid'] == 'kraken-buy-1'
    engine.dispose()
