"""Offline safety tests for the market gateway; no live exchange calls."""
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from infinity_grid.strategies.dynamic_trailing_market import (
    DynamicTrailingMarketGateway, UnsafeMarketSubmission,
)
from infinity_grid.strategies.trailing_execution import SellPhase


def gateway(*, available="1", truncated="1", response=None, lot_decimals=8):
    service = Mock()
    service.repository.get.return_value = (
        SimpleNamespace(sell=SimpleNamespace(
            phase=SellPhase.TRIGGERED, requested_volume=Decimal("1"))), 0)
    service.claim_sell_submission.return_value = object()
    exchange = Mock()
    exchange.truncate.return_value = truncated
    exchange.get_pair_balance.return_value = SimpleNamespace(base_available=available)
    exchange.get_asset_pair_info.return_value = SimpleNamespace(lot_decimals=lot_decimals)
    exchange.create_order.return_value = response if response is not None else SimpleNamespace(txid="sell-1")
    return DynamicTrailingMarketGateway(service, exchange, 123, allow_live_orders=True)


@pytest.mark.parametrize("balance", ["NaN", "Infinity", "-1", "0", "bad"])
def test_bad_balance_never_claims_or_submits(balance):
    subject = gateway(available=balance)
    with pytest.raises(UnsafeMarketSubmission):
        subject.submit_triggered_sell("buy-1")
    subject.service.claim_sell_submission.assert_not_called()
    subject.exchange.create_order.assert_not_called()


def test_precision_mismatch_never_submits():
    subject = gateway(truncated="0.999")
    with pytest.raises(UnsafeMarketSubmission):
        subject.submit_triggered_sell("buy-1")
    subject.exchange.create_order.assert_not_called()


@pytest.mark.parametrize("precision", [-1, 19, None, "eight"])
def test_unverifiable_lot_precision_blocks_submission(precision):
    subject = gateway(lot_decimals=precision)
    with pytest.raises(UnsafeMarketSubmission):
        subject.submit_triggered_sell("buy-1")
    subject.service.claim_sell_submission.assert_not_called()
    subject.exchange.create_order.assert_not_called()


def test_missing_txid_is_ambiguous_and_not_retried():
    subject = gateway(response=SimpleNamespace(txid=None))
    with pytest.raises(UnsafeMarketSubmission):
        subject.submit_triggered_sell("buy-1")
    subject.service.mark_submission_uncertain.assert_called_once_with("buy-1")
    assert subject.exchange.create_order.call_count == 1


def test_valid_acknowledgement_is_recorded():
    subject = gateway()
    assert subject.submit_triggered_sell("buy-1") == "sell-1"
    subject.service.confirm_sell.assert_called_once_with("buy-1", "sell-1")
