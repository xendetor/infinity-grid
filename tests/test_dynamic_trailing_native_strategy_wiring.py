"""Native trailing strategy wiring, without Kraken orders."""
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest

from infinity_grid.core.state_machine import StateMachine, States
from infinity_grid.strategies.grid_hodl_dynamic_trailing import GridHODLDynamicTrailingStrategy
from infinity_grid.strategies.trailing_execution import SellPhase


@pytest.mark.parametrize("state", [States.RUNNING, States.ERROR, States.SHUTDOWN_REQUESTED])
def test_native_arming_on_target_uses_service_not_local_reversal(state):
    strategy = object.__new__(GridHODLDynamicTrailingStrategy)
    strategy._ready_to_trade = True
    strategy._state_machine = StateMachine(initial_state=state)
    strategy._rest_api = SimpleNamespace(ws_symbol="BTC/EUR")
    strategy._trailing_repository = Mock()
    strategy._trailing_repository.list_positions.return_value = [(
        SimpleNamespace(sell=SimpleNamespace(phase=SellPhase.WATCHING),
                        trailing=SimpleNamespace(buy_txid="buy-1")), 1,
    )]
    strategy._trailing_service = Mock()
    strategy._reconcile_confirmed_sells = Mock()
    strategy._submit_triggered_sells = Mock()
    strategy._process_followup_buys = Mock()
    message = SimpleNamespace(channel="ticker", ticker_data=SimpleNamespace(
        symbol="BTC/EUR", last=52000,
    ))
    with patch("infinity_grid.strategies.grid_hodl.GridHODLStrategy.on_message"):
        strategy.on_message(message)
    if state is States.RUNNING:
        strategy._trailing_service.arm_native_sell.assert_called_once_with(
            "buy-1", Decimal("52000"),
        )
    else:
        strategy._trailing_service.arm_native_sell.assert_not_called()
        strategy._submit_triggered_sells.assert_not_called()
        strategy._process_followup_buys.assert_not_called()
    strategy._trailing_service.observe.assert_not_called()


def test_native_strategy_never_submits_when_live_disabled():
    strategy = object.__new__(GridHODLDynamicTrailingStrategy)
    strategy._config = SimpleNamespace(dry_run=False, userref=42)
    strategy._rest_api = Mock()
    strategy._trailing_service = Mock()
    strategy._trailing_market = None
    strategy._trailing_repository = Mock()
    strategy._trailing_repository.list_positions.return_value = [(
        SimpleNamespace(sell=SimpleNamespace(phase=SellPhase.TRIGGERED),
                        trailing=SimpleNamespace(buy_txid="buy-1")), 1,
    )]
    strategy._submit_triggered_sells()
    assert strategy._trailing_market.allow_live_orders is False
    strategy._rest_api.create_order.assert_not_called()
