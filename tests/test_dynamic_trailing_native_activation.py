"""Native activation tests without exchange access."""
from decimal import Decimal
from unittest.mock import Mock

from infinity_grid.strategies.dynamic_trailing_service import DynamicTrailingService
from infinity_grid.strategies.trailing_coordinator import TrailingPosition
from infinity_grid.strategies.trailing_execution import SellIntent, SellPhase
from infinity_grid.strategies.trailing_state import TrailingState


def _service():
    repo = Mock()
    position = TrailingPosition(
        TrailingState("buy-1", Decimal("50000"), Decimal("4"), Decimal("0.5")),
        SellIntent("buy-1", "dynamic-trailing:buy-1", Decimal("0.01")),
    )
    repo.get.return_value = (position, 2)
    repo.save.return_value = True
    return DynamicTrailingService(repo), repo


def test_native_activation_waits_for_profit_target():
    service, repo = _service()
    assert service.arm_native_sell("buy-1", Decimal("51999")) is False
    repo.save.assert_not_called()


def test_native_activation_persists_triggered_order_intent():
    service, repo = _service()
    assert service.arm_native_sell("buy-1", Decimal("52000")) is True
    updated, revision = repo.save.call_args.args
    assert revision == 2
    assert updated.trailing.armed is True
    assert updated.trailing.sell_pending is True
    assert updated.trailing.peak == Decimal("52000")
    assert updated.sell.phase is SellPhase.TRIGGERED


def test_native_activation_is_not_repeated_after_claim():
    service, repo = _service()
    position, _ = repo.get.return_value
    triggered = TrailingPosition(
        position.trailing.__class__(
            "buy-1", Decimal("50000"), Decimal("4"), Decimal("0.5"),
            peak=Decimal("52000"), armed=True, sell_pending=True,
        ), position.sell.trigger(),
    )
    repo.get.return_value = (triggered, 3)
    assert service.arm_native_sell("buy-1", Decimal("53000")) is False
    repo.save.assert_not_called()
