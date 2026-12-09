"""Offline database regression for follow-up buy handoff after restarts."""
from types import SimpleNamespace

from sqlalchemy import create_engine

from infinity_grid.strategies.trailing_followup import FollowupBuyHandoff


def test_followup_claim_survives_restart_and_prevents_duplicate(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'handoff.sqlite'}")
    db = SimpleNamespace(engine=engine)
    first = FollowupBuyHandoff(db, userref=42)
    assert first.register("sell-1", "buy-1")
    assert not first.register("sell-1", "buy-1")
    assert first.claim("sell-1")
    restarted = FollowupBuyHandoff(db, userref=42)
    assert restarted.get("sell-1")["phase"] == "uncertain"
    assert restarted.list_ready() == []
    assert not restarted.claim("sell-1")
    assert restarted.complete("sell-1", "followup-1")
    assert restarted.get("sell-1")["followup_txid"] == "followup-1"
    assert not restarted.complete("sell-1", "followup-2")
    engine.dispose()


def test_ready_handoff_survives_restart_and_userrefs_are_isolated(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'handoff.sqlite'}")
    db = SimpleNamespace(engine=engine)
    first = FollowupBuyHandoff(db, userref=42)
    assert first.register("sell-1", "buy-1")
    restarted = FollowupBuyHandoff(db, userref=42)
    assert len(restarted.list_ready()) == 1
    other = FollowupBuyHandoff(db, userref=43)
    assert other.get("sell-1") is None
    assert not other.claim("sell-1")
    engine.dispose()
