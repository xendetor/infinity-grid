"""Native sell: balance tolerance, deferral instead of a crash, Telegram lifecycle messages."""
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest

from infinity_grid.strategies import grid_hodl_dynamic_trailing as module
from infinity_grid.strategies.dynamic_trailing_native import (
    DynamicTrailingNativeGateway,
    InsufficientNativeSellBalance,
    UnsafeNativeTrailingSubmission,
)
from infinity_grid.strategies.grid_hodl_dynamic_trailing import GridHODLDynamicTrailingStrategy
from infinity_grid.strategies.trailing_execution import SellPhase

AMOUNT = Decimal("0.00023133")


# ---- gateway ------------------------------------------------------------------
def _gateway(base_available, truncated="0.00023133"):
    service = Mock()
    position = Mock()
    position.sell.phase = SellPhase.TRIGGERED
    position.sell.requested_volume = AMOUNT
    position.trailing.armed = True
    position.trailing.trail_percent = Decimal("0.5")
    service.repository.get.return_value = (position, 1)
    service.claim_sell_submission.return_value = object()
    exchange = Mock()
    exchange.get_asset_pair_info.return_value = SimpleNamespace(lot_decimals=8, ordermin="0.00005")
    exchange.truncate.return_value = truncated
    exchange.get_pair_balance.return_value = SimpleNamespace(base_available=base_available)
    exchange.create_order.return_value = SimpleNamespace(txid="OTRAIL-1")
    return DynamicTrailingNativeGateway(service, exchange, 42, allow_live_orders=True), service, exchange


def test_float_noise_in_the_free_balance_does_not_block_the_sale():
    # The free balance is "total - hold" in floating point. With no spare coins the
    # result can land a hair below the needed volume although nothing is missing.
    available = float(AMOUNT - Decimal("1E-17"))
    assert Decimal(str(available)) < AMOUNT  # the old exact comparison refused this
    gateway, service, exchange = _gateway(available)
    assert gateway.submit_armed_sell("buy-1") == "OTRAIL-1"
    exchange.create_order.assert_called_once()
    assert exchange.create_order.call_args.kwargs["price"] == "+0.5%"
    service.confirm_sell.assert_called_once_with("buy-1", "OTRAIL-1")


def test_a_real_shortage_of_one_lot_step_is_still_refused():
    gateway, service, exchange = _gateway(float(AMOUNT - Decimal("0.00000001")))
    with pytest.raises(InsufficientNativeSellBalance, match="Insufficient balance") as info:
        gateway.submit_armed_sell("buy-1")
    assert isinstance(info.value, UnsafeNativeTrailingSubmission)
    assert info.value.needed == AMOUNT
    exchange.create_order.assert_not_called()
    service.claim_sell_submission.assert_not_called()


def test_precision_mismatch_is_reported_as_deferrable_and_sends_nothing():
    gateway, service, exchange = _gateway(1.0, truncated="0.00023132")
    with pytest.raises(InsufficientNativeSellBalance):
        gateway.submit_armed_sell("buy-1")
    exchange.create_order.assert_not_called()


# ---- strategy helpers ---------------------------------------------------------
def _position(buy_txid="buy-1", phase=SellPhase.TRIGGERED, entry="43000", volume="0.00023133"):
    entry = Decimal(entry)
    return SimpleNamespace(
        trailing=SimpleNamespace(
            buy_txid=buy_txid, entry_price=entry, trail_percent=Decimal("0.5"),
            activation_price=entry * Decimal("1.04"),
        ),
        sell=SimpleNamespace(
            buy_txid=buy_txid, phase=phase, requested_volume=Decimal(volume),
            executed_volume=Decimal(0), exchange_txid=None,
        ),
    )


def _strategy(positions=()):
    strategy = object.__new__(GridHODLDynamicTrailingStrategy)
    strategy._config = SimpleNamespace(
        name="Dynamic Trailing BTC/EUR", dry_run=False, userref=42,
        base_currency="BTC", quote_currency="EUR", amount_per_grid=10,
        profit_target_percent=4.0, trailing_distance_percent=0.5,
    )
    strategy._ticker = 45141.4
    strategy._event_bus = Mock()
    strategy._rest_api = Mock()
    strategy._rest_api.rest_altname = "XBTEUR"
    strategy._exchange_domain = SimpleNamespace(
        BUY="buy", SELL="sell", CLOSED="closed", CANCELED="canceled", EXPIRED="expired",
    )
    strategy._trailing_market = Mock(allow_live_orders=True)
    strategy._trailing_repository = Mock()
    strategy._trailing_repository.list_positions.return_value = [(p, 1) for p in positions]
    return strategy


def _messages(strategy):
    return [call.kwargs["data"]["message"] for call in strategy._event_bus.publish.call_args_list]


# ---- sell submission ----------------------------------------------------------
def test_a_short_balance_defers_the_sale_instead_of_crashing_the_bot():
    strategy = _strategy([_position()])
    strategy._trailing_market.submit_armed_sell.side_effect = InsufficientNativeSellBalance(
        "Insufficient balance or precision mismatch", available=Decimal("0.0001"), needed=AMOUNT,
    )
    clock = {"t": 1000.0}
    with patch.object(module, "monotonic", lambda: clock["t"]):
        strategy._submit_triggered_sells()  # tries once, defers, must not raise
        assert strategy._trailing_market.submit_armed_sell.call_count == 1
        clock["t"] = 1030.0
        strategy._submit_triggered_sells()  # still inside the retry window
        assert strategy._trailing_market.submit_armed_sell.call_count == 1
        clock["t"] = 1061.0
        strategy._submit_triggered_sells()  # retry after 60 s
        assert strategy._trailing_market.submit_armed_sell.call_count == 2
    (message,) = _messages(strategy)  # one warning, not one per retry
    assert "Trailing-Verkauf wartet" in message
    assert "keine Order" in message


def test_other_unsafe_submission_errors_still_propagate():
    strategy = _strategy([_position()])
    strategy._trailing_market.submit_armed_sell.side_effect = UnsafeNativeTrailingSubmission(
        "Unverifiable Kraken constraints",
    )
    with pytest.raises(UnsafeNativeTrailingSubmission):
        strategy._submit_triggered_sells()


def test_started_trailing_sale_is_announced_with_its_buy_order():
    strategy = _strategy([_position()])
    strategy._trailing_market.submit_armed_sell.return_value = "OTRAIL-1"
    strategy._submit_triggered_sells()
    (message,) = _messages(strategy)
    assert "Trailing-Verkauf aktiv" in message
    assert "Kauf-Order » buy-1" in message
    assert "Verkaufs-Order » OTRAIL-1" in message
    assert "0.00023133 BTC" in message
    assert "Abstand » 0.5 %" in message


def test_nothing_is_announced_when_nothing_was_submitted():
    strategy = _strategy([_position()])
    strategy._trailing_market.submit_armed_sell.return_value = None
    strategy._submit_triggered_sells()
    assert not _messages(strategy)


# ---- buy confirmation ---------------------------------------------------------
def _buy_strategy(created=True):
    strategy = _strategy()
    strategy._rest_api.get_order_with_retry.return_value = SimpleNamespace(
        txid="B1", status="closed", side="buy", pair="XBTEUR", ordertype="limit",
        userref=42, client_order_id=None, price=43000.0, vol=0.00023133, vol_exec=0.00023133,
    )
    strategy._trailing_service = Mock()
    strategy._trailing_service.register_filled_buy.return_value = created
    strategy._orderbook_table = Mock()
    return strategy


def test_every_confirmed_buy_is_announced_with_the_trailing_target():
    for txid in ("B1", "B2", "B3"):  # not only the first one
        strategy = _buy_strategy()
        strategy._new_sell_order(43000.0, txid)
        strategy._orderbook_table.remove.assert_called_once_with(filters={"txid": txid})
        (message,) = _messages(strategy)
        assert "Kauf bestätigt" in message
        assert f"Kauf-Order » {txid}" in message
        assert "43000.00 EUR" in message
        assert "0.00023133 BTC" in message
        assert "Wartet auf Trailing-Start » 44720.00 EUR (+4 %)" in message
        assert "Trailing-Abstand » 0.5 %" in message


def test_an_already_registered_buy_does_not_repeat_the_message():
    strategy = _buy_strategy(created=False)
    strategy._new_sell_order(43000.0, "B1")
    assert not _messages(strategy)


def test_notification_failure_never_blocks_the_bookkeeping():
    strategy = _buy_strategy()
    strategy._event_bus.publish.side_effect = RuntimeError("telegram unreachable")
    strategy._new_sell_order(43000.0, "B1")  # must not raise
    strategy._trailing_service.register_filled_buy.assert_called_once()
    strategy._orderbook_table.remove.assert_called_once_with(filters={"txid": "B1"})


# ---- completed sale and follow-up buy -----------------------------------------
def _sold_strategy(registered=True):
    position = _position(phase=SellPhase.OPEN)
    position.sell.exchange_txid = "S1"
    strategy = _strategy([position])
    strategy._trailing_service = Mock()
    strategy._trailing_service.reconcile_fill.return_value = True
    strategy._followup_buys = Mock()
    strategy._followup_buys.register.return_value = registered
    order = SimpleNamespace(
        txid="S1", status="closed", side="sell", pair="XBTEUR", ordertype="trailing-stop",
        userref=42, client_order_id=None, price=45300.0, vol_exec=0.00023133,
    )
    return strategy, order


def test_a_completed_sale_names_its_buy_order_and_the_exact_gain():
    strategy, order = _sold_strategy()
    strategy._reconcile_confirmed_sells(order)
    (message,) = _messages(strategy)
    assert "Trailing-Verkauf ausgeführt" in message
    assert "Kauf-Order » buy-1" in message
    assert "Verkaufs-Order » S1" in message
    assert "Kaufpreis » 43000.00 EUR" in message
    assert "Verkaufspreis » 45300.00 EUR" in message
    assert "Gewinn » +5.35 % (+0.53 EUR, brutto, vor Gebühren)" in message


def test_a_completed_sale_is_not_announced_twice():
    strategy, order = _sold_strategy(registered=False)
    strategy._reconcile_confirmed_sells(order)
    assert not _messages(strategy)


def test_followup_buy_is_announced():
    strategy = _strategy()
    strategy._notify_followup_buy(41000.123)
    (message,) = _messages(strategy)
    assert "Folgekauf gesetzt" in message
    assert "41000.12 EUR" in message


# ---- buys the grid would silently ignore ---------------------------------------
def _filled_buy(**changes):
    fields = dict(
        txid="B9", side="buy", pair="XBTEUR", ordertype="limit", userref=0,
        client_order_id="0123456789abcdef0123456789abcdef",
    )
    fields.update(changes)
    return SimpleNamespace(**fields)


def test_a_buy_with_an_unknown_client_id_is_reported():
    strategy = _strategy()
    strategy._followup_buys = Mock()
    strategy._followup_buys.list_claimed.return_value = []
    strategy._warn_if_unrecognized_buy(_filled_buy())
    (message,) = _messages(strategy)
    assert "B9" in message
    assert "bitte bei Kraken prüfen" in message


@pytest.mark.parametrize("order", [
    _filled_buy(client_order_id=None, userref=42),  # normal grid buy
    _filled_buy(client_order_id=None, userref=0),   # manual trade, not ours
    _filled_buy(pair="XETHEUR"),                    # other pair
    _filled_buy(side="sell"),                       # sells are handled elsewhere
    None,
])
def test_normal_and_foreign_orders_do_not_trigger_the_warning(order):
    strategy = _strategy()
    strategy._followup_buys = Mock()
    strategy._followup_buys.list_claimed.return_value = []
    strategy._warn_if_unrecognized_buy(order)
    assert not _messages(strategy)
