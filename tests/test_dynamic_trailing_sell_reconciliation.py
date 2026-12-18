"""Mock-only tests for Kraken sell reconciliation; never submit orders."""
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from infinity_grid.strategies.grid_hodl_dynamic_trailing import GridHODLDynamicTrailingStrategy
from infinity_grid.strategies.trailing_execution import SellPhase


def make_strategy(phase=SellPhase.OPEN, volume=0.4, txid="sell-1", status="open"):
    strategy = object.__new__(GridHODLDynamicTrailingStrategy)
    intent = SimpleNamespace(phase=phase, exchange_txid=txid, buy_txid="buy-1",
                             requested_volume=Decimal("1"), executed_volume=Decimal("0"))
    strategy._trailing_repository = Mock()
    strategy._trailing_repository.list_positions.return_value = [(SimpleNamespace(sell=intent), 1)]
    strategy._trailing_service = Mock()
    strategy._followup_buys = Mock()
    strategy._rest_api = Mock()
    strategy._rest_api.rest_altname = "XBTEUR"
    strategy._config = SimpleNamespace(userref=123)
    strategy._exchange_domain = SimpleNamespace(SELL="sell", CLOSED="closed", CANCELED="canceled", EXPIRED="expired")
    order = SimpleNamespace(txid=txid, side="sell", pair="XBTEUR", userref=123, vol_exec=volume, status=status)
    strategy._rest_api.get_order_with_retry.return_value = order
    return strategy


def test_confirmed_sell_reconciles_cumulative_volume():
    strategy = make_strategy(volume=0.4)
    strategy._reconcile_confirmed_sells()
    strategy._trailing_service.reconcile_fill.assert_called_once_with("buy-1", Decimal("0.4"))
    strategy._rest_api.create_order.assert_not_called()


def test_closed_sell_reconciles_full_volume():
    strategy = make_strategy(volume=1, status="closed")
    strategy._trailing_service.reconcile_fill.return_value = True
    strategy._reconcile_confirmed_sells()
    strategy._trailing_service.reconcile_fill.assert_called_once_with("buy-1", Decimal("1"))
    strategy._followup_buys.register.assert_called_once_with("sell-1", "buy-1")


def test_open_sell_does_not_complete_even_with_full_reported_volume():
    strategy = make_strategy(volume=1, status="open")
    strategy._reconcile_confirmed_sells()
    strategy._followup_buys.register.assert_not_called()


def test_foreign_sell_is_rejected():
    strategy = make_strategy()
    strategy._rest_api.get_order_with_retry.return_value.userref = 999
    with pytest.raises(ValueError, match="does not belong"):
        strategy._reconcile_confirmed_sells()
    strategy._trailing_service.reconcile_fill.assert_not_called()


def test_unknown_submission_is_not_retried():
    strategy = make_strategy(phase=SellPhase.UNKNOWN, txid=None)
    strategy._reconcile_confirmed_sells()
    strategy._rest_api.get_order_with_retry.assert_not_called()
    strategy._rest_api.create_order.assert_not_called()


def test_overfill_is_rejected():
    strategy = make_strategy(volume=1.1)
    with pytest.raises(ValueError, match="Invalid cumulative"):
        strategy._reconcile_confirmed_sells()
    strategy._trailing_service.reconcile_fill.assert_not_called()


def test_untracked_sell_fill_fails_closed():
    strategy = make_strategy()
    strategy._rest_api.get_order_with_retry.return_value.txid = "orphan-sell"
    with pytest.raises(ValueError, match="Untracked sell"):
        strategy.handle_filled_order_event("orphan-sell")
    strategy._rest_api.create_order.assert_not_called()
