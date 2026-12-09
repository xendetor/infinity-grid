"""Offline safety checks for native trailing submission; never place real orders."""
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from infinity_grid.strategies.dynamic_trailing_native import (
    DynamicTrailingNativeGateway, UnsafeNativeTrailingSubmission,
)
from infinity_grid.strategies.trailing_execution import SellPhase
from infinity_grid.strategies.trailing_order_reference import trailing_client_order_id


def _gateway(phase=SellPhase.TRIGGERED, armed=True, live=False):
    position = SimpleNamespace(
        sell=SimpleNamespace(phase=phase, requested_volume=Decimal("0.01")),
        trailing=SimpleNamespace(armed=armed, trail_percent=Decimal("0.5")),
    )
    service = Mock()
    service.repository.get.return_value = (position, 1)
    service.claim_sell_submission.return_value = object()
    exchange = Mock()
    exchange.get_asset_pair_info.return_value = SimpleNamespace(lot_decimals=8, ordermin="0.0001")
    exchange.truncate.return_value = "0.01"
    exchange.get_pair_balance.return_value = SimpleNamespace(base_available="0.01")
    exchange.create_order.return_value = SimpleNamespace(txid="native-123")
    return DynamicTrailingNativeGateway(service, exchange, 42, allow_live_orders=live), service, exchange


def test_native_submission_locked_by_default():
    gateway, service, exchange = _gateway()
    with pytest.raises(UnsafeNativeTrailingSubmission):
        gateway.submit_armed_sell("buy-1")
    service.claim_sell_submission.assert_not_called()
    exchange.create_order.assert_not_called()


def test_native_submission_requires_activation():
    gateway, service, exchange = _gateway(armed=False, live=True)
    with pytest.raises(UnsafeNativeTrailingSubmission):
        gateway.submit_armed_sell("buy-1")
    exchange.create_order.assert_not_called()


def test_native_order_uses_relative_offset_and_persists_txid():
    gateway, service, exchange = _gateway(live=True)
    assert gateway.submit_armed_sell("buy-1") == "native-123"
    exchange.truncate.assert_called_once_with(amount=Decimal("0.01"), amount_type="volume")
    exchange.create_order.assert_called_once_with(
        ordertype="trailing-stop", side="sell", volume=0.01,
        price="+0.5%", userref=None, validate=False,
        client_order_id=trailing_client_order_id("sell", 42, "buy-1"),
    )
    service.confirm_sell.assert_called_once_with("buy-1", "native-123")


def test_missing_ordermin_fails_before_claim():
    gateway, service, exchange = _gateway(live=True)
    exchange.get_asset_pair_info.return_value.ordermin = None
    with pytest.raises(UnsafeNativeTrailingSubmission):
        gateway.submit_armed_sell("buy-1")
    service.claim_sell_submission.assert_not_called()
    exchange.create_order.assert_not_called()


def test_precision_mismatch_fails_before_claim():
    gateway, service, exchange = _gateway(live=True)
    exchange.truncate.return_value = "0.009"
    with pytest.raises(UnsafeNativeTrailingSubmission):
        gateway.submit_armed_sell("buy-1")
    service.claim_sell_submission.assert_not_called()
    exchange.create_order.assert_not_called()


def test_timeout_marks_submission_uncertain_without_retry():
    gateway, service, exchange = _gateway(live=True)
    exchange.create_order.side_effect = TimeoutError("unknown acceptance")
    with pytest.raises(TimeoutError):
        gateway.submit_armed_sell("buy-1")
    service.mark_submission_uncertain.assert_called_once_with("buy-1")
    assert exchange.create_order.call_count == 1


def test_missing_txid_blocks_retries():
    gateway, service, exchange = _gateway(live=True)
    exchange.create_order.return_value = SimpleNamespace(txid=None)
    with pytest.raises(UnsafeNativeTrailingSubmission):
        gateway.submit_armed_sell("buy-1")
    service.mark_submission_uncertain.assert_called_once_with("buy-1")
