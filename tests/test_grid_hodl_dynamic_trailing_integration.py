"""Focused integration seam tests, without live Kraken calls."""
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import Mock

from infinity_grid.strategies.grid_hodl_dynamic_trailing import GridHODLDynamicTrailingStrategy


def test_confirmed_buy_creates_persistent_position_without_limit_sell():
    strategy = object.__new__(GridHODLDynamicTrailingStrategy)
    strategy._config = SimpleNamespace(userref=42, profit_target_percent=4.0, trailing_distance_percent=0.5, dry_run=False)
    strategy._exchange_domain = SimpleNamespace(CLOSED="closed", BUY="buy")
    strategy._rest_api = Mock(rest_altname="BTCEUR")
    strategy._rest_api.get_order_with_retry.return_value = SimpleNamespace(
        status="closed", vol_exec=Decimal("0.01"), price=50000,
        side="buy", pair="BTCEUR", userref=42,
    )
    strategy._orderbook_table = Mock()
    strategy._trailing_service = Mock()
    strategy._new_sell_order(52000, "buy-1")
    strategy._trailing_service.register_filled_buy.assert_called_once_with(
        buy_txid="buy-1", entry_price=Decimal("50000"),
        executed_volume=Decimal("0.01"), target_percent=Decimal("4.0"),
        trail_percent=Decimal("0.5"),
    )
    strategy._rest_api.create_order.assert_not_called()


def test_unconfirmed_buy_does_not_create_position():
    strategy = object.__new__(GridHODLDynamicTrailingStrategy)
    strategy._config = SimpleNamespace(dry_run=False)
    strategy._exchange_domain = SimpleNamespace(CLOSED="closed")
    strategy._rest_api = Mock()
    strategy._rest_api.get_order_with_retry.return_value = SimpleNamespace(status="open", vol_exec=0)
    strategy._trailing_service = Mock()
    strategy._new_sell_order(52000, "buy-1")
    strategy._trailing_service.register_filled_buy.assert_not_called()
