"""Exercise the persistent lifecycle without contacting Kraken."""
from decimal import Decimal
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine

from infinity_grid.infrastructure.dynamic_trailing import DynamicTrailingRepository
from infinity_grid.strategies.dynamic_trailing_service import DynamicTrailingService
from infinity_grid.strategies.trailing_execution import SellPhase


def test_full_persistent_state_lifecycle(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'state.sqlite'}")
    repo = DynamicTrailingRepository(SimpleNamespace(engine=engine), 101)
    service = DynamicTrailingService(repo)
    assert service.register_filled_buy("buy-a", Decimal("50000"), Decimal("0.01"), Decimal("4"), Decimal("0.5"))
    assert not service.register_filled_buy("buy-a", Decimal("50000"), Decimal("0.01"), Decimal("4"), Decimal("0.5"))
    assert not service.observe("buy-a", Decimal("51000"))
    assert not service.observe("buy-a", Decimal("52000"))
    assert not service.observe("buy-a", Decimal("54000"))
    assert service.observe("buy-a", Decimal("53730"))
    restarted = DynamicTrailingService(DynamicTrailingRepository(SimpleNamespace(engine=engine), 101))
    assert restarted.claim_sell_submission("buy-a").phase is SellPhase.SUBMITTING
    assert restarted.claim_sell_submission("buy-a") is None
    restarted.mark_submission_uncertain("buy-a")
    assert restarted.claim_sell_submission("buy-a") is None
    restarted.confirm_sell("buy-a", "kraken-sell-1")
    assert not restarted.reconcile_fill("buy-a", Decimal("0.004"))
    assert restarted.reconcile_fill("buy-a", Decimal("0.01"))
    assert restarted.claim_sell_submission("buy-a") is None
    engine.dispose()


def test_rejects_invalid_price_without_mutating_state(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'state.sqlite'}")
    repo = DynamicTrailingRepository(SimpleNamespace(engine=engine), 101)
    service = DynamicTrailingService(repo)
    service.register_filled_buy("buy-a", Decimal("50000"), Decimal("0.01"), Decimal("4"), Decimal("0.5"))
    with pytest.raises(ValueError):
        service.observe("buy-a", Decimal("NaN"))
    assert repo.get("buy-a")[1] == 0
    engine.dispose()
