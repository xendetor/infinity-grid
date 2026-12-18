"""Offline durability tests for the GridHODL follow-up handoff."""
from sqlalchemy import create_engine

from infinity_grid.strategies.trailing_followup import FollowupBuyHandoff


class DB:
    def __init__(self):
        self.engine = create_engine("sqlite://")


def test_handoff_survives_reinstantiation_and_never_reclaims():
    db = DB()
    first = FollowupBuyHandoff(db, 123)
    assert first.register("sell-1", "buy-1")
    assert not first.register("sell-1", "buy-1")
    assert first.claim("sell-1")
    second = FollowupBuyHandoff(db, 123)
    assert not second.claim("sell-1")
    assert second.list_ready() == []
    assert second.get("sell-1")["phase"] == "uncertain"
    assert second.complete("sell-1", "new-buy-1")
    assert second.get("sell-1")["phase"] == "submitted"
    assert not second.claim("sell-1")


def test_handoffs_are_scoped_by_userref():
    db = DB()
    a = FollowupBuyHandoff(db, 123)
    b = FollowupBuyHandoff(db, 456)
    a.register("sell-1", "buy-1")
    assert b.get("sell-1") is None
