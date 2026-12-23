"""A filled buy must become a trailing position, also when Kraken reports it oddly.

Live case (ETH/EUR): the buy was ordered with 0.00698445 ETH, Kraken closed it with
0.00698444 ETH executed (one lot step less). The strict volume comparison refused it,
so the position was never created and no trailing sale would ever have been placed.
"""
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest

from infinity_grid.strategies import grid_hodl_dynamic_trailing as module
from infinity_grid.strategies.grid_hodl_dynamic_trailing import (
    BUY_CONFIRM_MAX_TRIES,
    BUY_CONFIRM_RETRY_SECONDS,
    GridHODLDynamicTrailingStrategy,
)

TXID = "ORQJNJ-OY5FG-2HZRDR"


class FakeUnsoldTable:
    """Minimal stand-in for the grid's table of unsold buy orders."""

    def __init__(self):
        self.rows = {}

    def get(self, filters=None):
        txid = (filters or {}).get("txid")
        rows = [r for r in self.rows.values() if txid is None or r["txid"] == txid]
        return SimpleNamespace(first=lambda: rows[0] if rows else None)

    def add(self, txid, price):
        self.rows[txid] = {"txid": txid, "price": price}

    def remove(self, txid):
        self.rows.pop(txid, None)


def _order(status="closed", vol="0.00698445", vol_exec="0.00698444", side="buy",
           price=1431.75, txid=TXID):
    return SimpleNamespace(
        txid=txid, status=status, side=side, pair="XETHEUR", ordertype="limit", userref=42,
        client_order_id=None, price=price, vol=float(vol), vol_exec=float(vol_exec),
    )


def _strategy(order=None, *, with_table=True):
    s = object.__new__(GridHODLDynamicTrailingStrategy)
    s._config = SimpleNamespace(
        name="Dynamic Trailing ETH/EUR", dry_run=False, userref=42, base_currency="ETH",
        quote_currency="EUR", profit_target_percent=4.0, trailing_distance_percent=0.5,
        amount_per_grid=10,
    )
    s._event_bus = Mock()
    s._exchange_domain = SimpleNamespace(BUY="buy", SELL="sell", CLOSED="closed", OPEN="open")
    s._rest_api = Mock()
    s._rest_api.rest_altname = "XETHEUR"
    s._rest_api.get_order_with_retry.return_value = order or _order()
    s._trailing_service = Mock()
    s._trailing_service.register_filled_buy.return_value = True
    s._orderbook_table = Mock()
    if with_table:
        s._unsold_buy_order_txids_table = FakeUnsoldTable()
    return s


def _published(strategy):
    return [call.kwargs["data"]["message"] for call in strategy._event_bus.publish.call_args_list]


@pytest.fixture
def clock():
    state = {"t": 1000.0}
    with patch.object(module, "monotonic", lambda: state["t"]):
        yield state


@pytest.fixture
def buy_message():
    with patch.object(module, "buy_confirmed_message", return_value="BUY-CONFIRMED") as mock:
        yield mock


# ---- the live case ------------------------------------------------------------------
def test_a_closed_buy_one_lot_step_short_still_becomes_a_position(clock, buy_message):
    s = _strategy(_order(vol="0.00698445", vol_exec="0.00698444"))
    s._new_sell_order(1460.38, TXID)
    s._trailing_service.register_filled_buy.assert_called_once()
    kwargs = s._trailing_service.register_filled_buy.call_args.kwargs
    assert kwargs["buy_txid"] == TXID
    assert kwargs["entry_price"] == Decimal("1431.75")
    assert kwargs["executed_volume"] == Decimal("0.00698444")  # what is really held
    s._orderbook_table.remove.assert_called_once_with(filters={"txid": TXID})
    assert _published(s) == ["BUY-CONFIRMED"]
    assert buy_message.call_args.kwargs["volume"] == Decimal("0.00698444")
    assert buy_message.call_args.kwargs["buy_txid"] == TXID


def test_an_exactly_filled_buy_works_as_before(clock, buy_message):
    s = _strategy(_order(vol="0.00022612", vol_exec="0.00022612", price=44224.0))
    s._new_sell_order(45108.0, TXID)
    assert s._trailing_service.register_filled_buy.call_args.kwargs["executed_volume"] == Decimal("0.00022612")


@pytest.mark.parametrize("vol, vol_exec, ok", [
    ("1.00000000", "0.99000000", True),    # exactly 1 % short: accepted
    ("1.00000000", "0.99000001", True),
    ("1.00000000", "0.98999999", False),   # just beyond 1 %
    ("1.00000000", "0.50000000", False),   # half filled
    ("1.00000000", "1.00000001", False),   # more than ordered: not plausible
])
def test_the_tolerance_is_one_percent_of_the_ordered_volume(clock, buy_message, vol, vol_exec, ok):
    s = _strategy(_order(vol=vol, vol_exec=vol_exec))
    s._new_sell_order(1460.0, TXID)
    assert (s._trailing_service.register_filled_buy.call_count == 1) is ok


# ---- an implausible volume is never silent -------------------------------------------
def test_a_clearly_different_volume_is_reported_and_not_tracked(clock):
    s = _strategy(_order(vol="1.0", vol_exec="0.5"))
    s._new_sell_order(1460.0, TXID)  # must not raise
    s._trailing_service.register_filled_buy.assert_not_called()
    s._orderbook_table.remove.assert_not_called()
    (message,) = _published(s)
    assert TXID in message and "bitte bei Kraken prüfen" in message
    assert "ausgeführt 0.5" in message and "bestellt 1.0" in message


def test_the_volume_warning_comes_at_most_once_per_hour(clock):
    s = _strategy(_order(vol="1.0", vol_exec="0.5"))
    for step in (0, 600, 1200):
        clock["t"] = 1000.0 + step
        s._new_sell_order(1460.0, TXID)
    assert len(_published(s)) == 1
    clock["t"] = 1000.0 + 3700
    s._new_sell_order(1460.0, TXID)
    assert len(_published(s)) == 2


def test_an_implausible_volume_does_not_stay_in_the_retry_table(clock):
    s = _strategy(_order(vol="1.0", vol_exec="0.5"))
    s._unsold_buy_order_txids_table.add(TXID, 1460.0)
    s._new_sell_order(1460.0, TXID)
    assert not s._unsold_buy_order_txids_table.rows


# ---- a lagging confirmation is retried at a fixed pace ----------------------------------
def test_a_buy_that_is_not_closed_yet_is_retried_not_forgotten(clock, buy_message):
    s = _strategy(_order(status="open", vol_exec="0"))
    s._new_sell_order(1460.38, TXID)
    s._trailing_service.register_filled_buy.assert_not_called()
    assert s._unsold_buy_order_txids_table.rows[TXID]["price"] == 1460.38  # the grid retries it
    assert not _published(s)


def test_the_retry_costs_one_rest_call_per_interval_not_one_per_tick(clock, buy_message):
    s = _strategy(_order(status="open", vol_exec="0"))
    for _ in range(200):  # the grid calls this on every ticker update while the entry exists
        s._new_sell_order(1460.38, TXID)
    assert s._rest_api.get_order_with_retry.call_count == 1
    clock["t"] += BUY_CONFIRM_RETRY_SECONDS + 1
    s._new_sell_order(1460.38, TXID)
    assert s._rest_api.get_order_with_retry.call_count == 2


def test_once_kraken_confirms_the_position_is_created_and_the_retry_ends(clock, buy_message):
    s = _strategy(_order(status="open", vol_exec="0"))
    s._new_sell_order(1460.38, TXID)
    assert TXID in s._unsold_buy_order_txids_table.rows
    s._rest_api.get_order_with_retry.return_value = _order()
    clock["t"] += BUY_CONFIRM_RETRY_SECONDS + 1
    s._new_sell_order(1460.38, TXID)
    s._trailing_service.register_filled_buy.assert_called_once()
    assert not s._unsold_buy_order_txids_table.rows
    assert _published(s) == ["BUY-CONFIRMED"]
    for _ in range(10):  # nothing is asked any more
        s._new_sell_order(1460.38, TXID)
    assert s._rest_api.get_order_with_retry.call_count == 2 + 10


def test_a_zero_executed_volume_counts_as_not_confirmed(clock, buy_message):
    s = _strategy(_order(status="closed", vol_exec="0"))
    s._new_sell_order(1460.38, TXID)
    s._trailing_service.register_filled_buy.assert_not_called()
    assert TXID in s._unsold_buy_order_txids_table.rows


def test_the_retry_gives_up_after_the_limit_and_says_so(clock, buy_message):
    s = _strategy(_order(status="open", vol_exec="0"))
    for _ in range(BUY_CONFIRM_MAX_TRIES + 1):
        s._new_sell_order(1460.38, TXID)
        clock["t"] += BUY_CONFIRM_RETRY_SECONDS + 1
    assert not s._unsold_buy_order_txids_table.rows  # no endless polling
    s._trailing_service.register_filled_buy.assert_not_called()
    (message,) = _published(s)
    assert TXID in message and "nicht als ausgeführt bestätigt" in message
    calls = s._rest_api.get_order_with_retry.call_count
    assert calls == BUY_CONFIRM_MAX_TRIES + 1


# ---- unchanged behaviour ------------------------------------------------------------------
def test_dry_run_does_nothing(clock):
    s = _strategy()
    s._config.dry_run = True
    s._new_sell_order(1460.0, TXID)
    s._rest_api.get_order_with_retry.assert_not_called()


def test_a_missing_buy_id_is_ignored(clock):
    s = _strategy()
    s._new_sell_order(1460.0, None)
    s._rest_api.get_order_with_retry.assert_not_called()


def test_a_sell_order_is_refused_as_a_buy(clock):
    s = _strategy(_order(side="sell"))
    with pytest.raises(ValueError, match="does not belong"):
        s._new_sell_order(1460.0, TXID)
    s._trailing_service.register_filled_buy.assert_not_called()


def test_a_buy_of_another_pair_is_refused(clock):
    order = _order()
    order.pair = "XXBTZEUR"
    s = _strategy(order)
    with pytest.raises(ValueError, match="does not belong"):
        s._new_sell_order(1460.0, TXID)


def test_an_invalid_price_is_refused(clock):
    s = _strategy(_order(price=0))
    with pytest.raises(ValueError, match="Invalid confirmed buy price"):
        s._new_sell_order(1460.0, TXID)


def test_an_already_registered_buy_does_not_repeat_the_message(clock, buy_message):
    s = _strategy()
    s._trailing_service.register_filled_buy.return_value = False
    s._new_sell_order(1460.0, TXID)
    assert not _published(s)
    s._orderbook_table.remove.assert_called_once()


def test_a_failing_notification_never_blocks_the_position(clock, buy_message):
    s = _strategy()
    s._event_bus.publish.side_effect = RuntimeError("telegram unreachable")
    s._new_sell_order(1460.0, TXID)  # must not raise
    s._trailing_service.register_filled_buy.assert_called_once()
    s._orderbook_table.remove.assert_called_once_with(filters={"txid": TXID})


def test_it_also_works_without_the_unsold_table(clock, buy_message):
    s = _strategy(with_table=False)
    s._new_sell_order(1460.0, TXID)
    s._trailing_service.register_filled_buy.assert_called_once()
    s2 = _strategy(_order(status="open", vol_exec="0"), with_table=False)
    s2._new_sell_order(1460.0, TXID)  # retries are skipped, nothing breaks
    s2._trailing_service.register_filled_buy.assert_not_called()
