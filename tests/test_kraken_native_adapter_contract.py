"""Offline adapter contract tests: native Kraken stop uses existing create_order.

No network access, real credentials, or live orders are used.
"""
from unittest.mock import Mock

import pytest

from infinity_grid.adapters.exchanges.kraken import KrakenExchangeRESTServiceAdapter


def adapter_with_mock_trade():
    adapter = object.__new__(KrakenExchangeRESTServiceAdapter)
    trade = Mock()
    trade.create_order.return_value = {"txid": ["NATIVE-123"]}
    adapter._KrakenExchangeRESTServiceAdapter__trade_service = trade
    adapter._KrakenExchangeRESTServiceAdapter__asset_class = "currency"
    adapter.__dict__["rest_altname"] = "BTCEUR"
    return adapter, trade


def test_native_trailing_relative_offset_is_forwarded_unchanged():
    adapter, trade = adapter_with_mock_trade()
    result = adapter.create_order(
        ordertype="trailing-stop", side="sell", volume=0.01,
        price="+0.5%", userref=42, validate=False,
    )
    assert result.txid == "NATIVE-123"
    trade.create_order.assert_called_once_with(
        ordertype="trailing-stop", side="sell", volume=0.01,
        pair="BTCEUR", price="+0.5%", userref=42,
        validate=False, oflags=None,
        extra_params={"asset_class": "currency"},
    )


def test_legacy_limit_numeric_price_is_preserved():
    adapter, trade = adapter_with_mock_trade()
    adapter.create_order(
        ordertype="limit", side="buy", volume=0.01,
        price=50000.0, userref=42,
    )
    assert trade.create_order.call_args.kwargs["price"] == 50000.0


def test_sdk_rejection_is_not_masked_as_success():
    adapter, trade = adapter_with_mock_trade()
    trade.create_order.side_effect = RuntimeError("Kraken rejected order")
    with pytest.raises(RuntimeError, match="Kraken rejected"):
        adapter.create_order(
            ordertype="trailing-stop", side="sell", volume=0.01,
            price="+0.5%", userref=42,
        )
