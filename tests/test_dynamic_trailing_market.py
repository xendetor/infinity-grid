"""Mock-only tests; no Kraken credentials or real orders."""
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from infinity_grid.strategies.dynamic_trailing_market import (
    DynamicTrailingMarketGateway, UnsafeMarketSubmission,
)
from infinity_grid.strategies.trailing_execution import SellIntent, SellPhase
from infinity_grid.strategies.trailing_state import TrailingState
from infinity_grid.strategies.trailing_coordinator import TrailingPosition


def setup_gateway(phase=SellPhase.TRIGGERED, allow=False):
    position = TrailingPosition(
        TrailingState("buy-1", Decimal("50000"), Decimal("4"), Decimal("0.5"),
                      peak=Decimal("54000"), armed=True, sell_pending=True),
        SellIntent("buy-1", "dynamic-trailing:buy-1", Decimal("0.01"), phase=phase),
    )
    repo = Mock()
    repo.get.return_value = (position, 1)
    service = Mock(repository=repo)
    service.claim_sell_submission.return_value = position.sell
    exchange = Mock()
    exchange.truncate.return_value = "0.01"
    exchange.get_asset_pair_info.return_value = SimpleNamespace(lot_decimals=8)
    exchange.get_pair_balance.return_value = SimpleNamespace(base_available=0.02)
    exchange.create_order.return_value = SimpleNamespace(txid="sell-1")
    return DynamicTrailingMarketGateway(service, exchange, 123, allow_live_orders=allow), service, exchange


def test_live_orders_disabled_by_default():
    gateway, service, exchange = setup_gateway()
    with pytest.raises(UnsafeMarketSubmission, match="disabled"):
        gateway.submit_triggered_sell("buy-1")
    exchange.create_order.assert_not_called()
    service.claim_sell_submission.assert_not_called()


def test_only_triggered_phase_can_submit():
    gateway, service, exchange = setup_gateway(SellPhase.UNKNOWN, allow=True)
    assert gateway.submit_triggered_sell("buy-1") is None
    exchange.create_order.assert_not_called()


def test_precision_mismatch_fails_before_claim():
    gateway, service, exchange = setup_gateway(allow=True)
    exchange.truncate.return_value = "0.009"
    with pytest.raises(UnsafeMarketSubmission, match="precision"):
        gateway.submit_triggered_sell("buy-1")
    service.claim_sell_submission.assert_not_called()


def test_missing_lot_precision_fails_closed_before_claim():
    gateway, service, exchange = setup_gateway(allow=True)
    exchange.get_asset_pair_info.return_value = SimpleNamespace(lot_decimals=None)
    with pytest.raises(UnsafeMarketSubmission, match="precision"):
        gateway.submit_triggered_sell("buy-1")
    service.claim_sell_submission.assert_not_called()
    exchange.create_order.assert_not_called()


def test_success_confirms_exchange_id():
    gateway, service, exchange = setup_gateway(allow=True)
    assert gateway.submit_triggered_sell("buy-1") == "sell-1"
    service.claim_sell_submission.assert_called_once_with("buy-1")
    exchange.create_order.assert_called_once()
    service.confirm_sell.assert_called_once_with("buy-1", "sell-1")


def test_timeout_marks_unknown_and_never_retries():
    gateway, service, exchange = setup_gateway(allow=True)
    exchange.create_order.side_effect = TimeoutError("Kraken timed out")
    with pytest.raises(TimeoutError):
        gateway.submit_triggered_sell("buy-1")
    service.mark_submission_uncertain.assert_called_once_with("buy-1")
    assert exchange.create_order.call_count == 1
