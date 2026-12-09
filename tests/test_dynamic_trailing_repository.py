"""Regression tests for durable trailing positions, without exchange access."""
from decimal import Decimal
from types import SimpleNamespace

from sqlalchemy import create_engine

from infinity_grid.infrastructure.dynamic_trailing import DynamicTrailingRepository
from infinity_grid.strategies.trailing_coordinator import TrailingPosition
from infinity_grid.strategies.trailing_execution import SellIntent, SellPhase
from infinity_grid.strategies.trailing_state import TrailingState


def _position(txid="buy-1"):
    return TrailingPosition(
        TrailingState(txid, Decimal("50000"), Decimal("4"), Decimal("0.5")),
        SellIntent(txid, f"sell-{txid}", Decimal("0.01")),
    )


def test_restart_retains_peak_and_prevents_duplicate_buy_registration(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'positions.sqlite'}")
    db = SimpleNamespace(engine=engine)
    first = DynamicTrailingRepository(db, 42)
    assert first.create(_position())
    assert not first.create(_position())
    position, revision = first.get("buy-1")
    position, triggered = position.observe(Decimal("52000"))
    assert not triggered
    position, triggered = position.observe(Decimal("54000"))
    assert not triggered
    assert first.save(position, revision)
    second = DynamicTrailingRepository(db, 42)
    restored, revision = second.get("buy-1")
    assert restored.trailing.peak == Decimal("54000")
    assert restored.trailing.trigger_price == Decimal("53730.000")
    assert revision == 1
    assert not first.save(position, 0)
    engine.dispose()


def test_trigger_and_sell_intent_are_atomic_and_scoped(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'positions.sqlite'}")
    db = SimpleNamespace(engine=engine)
    repo = DynamicTrailingRepository(db, 42)
    other = DynamicTrailingRepository(db, 43)
    assert repo.create(_position())
    assert other.get("buy-1") is None
    state, revision = repo.get("buy-1")
    state, _ = state.observe(Decimal("54000"))
    state, triggered = state.observe(Decimal("53730"))
    assert triggered
    assert state.sell.phase is SellPhase.TRIGGERED
    assert repo.save(state, revision)
    restored, revision = repo.get("buy-1")
    assert restored.trailing.sell_pending
    assert restored.sell.phase is SellPhase.TRIGGERED
    assert not restored.observe(Decimal("53000"))[1]
    from dataclasses import replace
    submitting = replace(restored, sell=restored.sell.begin_submission())
    assert repo.save(submitting, revision)
    reloaded, _ = DynamicTrailingRepository(db, 42).get("buy-1")
    assert reloaded.sell.phase is SellPhase.SUBMITTING
    assert not reloaded.sell.may_submit
    engine.dispose()
