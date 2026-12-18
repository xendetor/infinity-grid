"""Offline safety regression for native Kraken trailing restart states."""
from decimal import Decimal
from unittest.mock import Mock

import pytest

from infinity_grid.strategies.dynamic_trailing_native import (
    DynamicTrailingNativeGateway,
    UnsafeNativeTrailingSubmission,
)
from infinity_grid.strategies.trailing_execution import SellIntent, SellPhase


def _intent():
    return SellIntent("buy-1", "dynamic-trailing:buy-1", Decimal("0.1"))


def test_unknown_submission_cannot_be_resubmitted():
    intent = _intent().trigger().begin_submission().submission_uncertain()
    assert intent.phase is SellPhase.UNKNOWN
    assert not intent.may_submit
    with pytest.raises(ValueError):
        intent.begin_submission()


def test_submitting_state_is_not_retryable_after_restart():
    intent = _intent().trigger().begin_submission()
    assert intent.phase is SellPhase.SUBMITTING
    assert not intent.may_submit
    with pytest.raises(ValueError):
        intent.begin_submission()


def test_unknown_order_can_be_confirmed_once_by_txid():
    intent = _intent().trigger().begin_submission().submission_uncertain()
    confirmed = intent.confirm_order("kraken-sell-1")
    assert confirmed.phase is SellPhase.OPEN
    assert confirmed.exchange_txid == "kraken-sell-1"
    with pytest.raises(ValueError):
        confirmed.confirm_order("kraken-sell-2")


def test_native_gateway_never_calls_exchange_for_unknown_submission():
    service = Mock()
    exchange = Mock()
    position = Mock()
    position.sell.phase = SellPhase.UNKNOWN
    service.repository.get.return_value = (position, 3)
    gateway = DynamicTrailingNativeGateway(service, exchange, 42, allow_live_orders=True)
    assert gateway.submit_armed_sell("buy-1") is None
    exchange.create_order.assert_not_called()


def test_native_gateway_live_lock_blocks_triggered_submission():
    service = Mock()
    exchange = Mock()
    position = Mock()
    position.sell.phase = SellPhase.TRIGGERED
    position.trailing.armed = True
    service.repository.get.return_value = (position, 1)
    gateway = DynamicTrailingNativeGateway(service, exchange, 42)
    with pytest.raises(UnsafeNativeTrailingSubmission, match="disabled"):
        gateway.submit_armed_sell("buy-1")
    exchange.create_order.assert_not_called()
