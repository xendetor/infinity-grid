"""Rate limits must not shut the bot down, and a waiting follow-up buy must not poll Kraken.

Situation from the live log: a follow-up buy waited for a free grid slot and asked
Kraken about its sale on every ticker update until the API rate limit stopped the bot.
"""
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import Mock, PropertyMock, patch

import pytest

from infinity_grid.core.state_machine import StateMachine, States
from infinity_grid.strategies import grid_hodl_dynamic_trailing as module
from infinity_grid.strategies.grid_hodl_dynamic_trailing import GridHODLDynamicTrailingStrategy
from infinity_grid.strategies.trailing_errors import is_transient_exchange_error
from infinity_grid.strategies.trailing_execution import SellPhase

SELL = "OSELL-1"
LIMIT_TEXT = "API rate limit exceeded. Please check your rate limits.\nDetails: {'error': ['EAPI:Rate limit exceeded']}"


class KrakenApiLimitExceededError(Exception):
    """Same class name as the SDK exception that stopped the bot."""


# ---- classification ---------------------------------------------------------------
@pytest.mark.parametrize("exc", [
    KrakenApiLimitExceededError(LIMIT_TEXT),
    KrakenApiLimitExceededError(),
    RuntimeError("EAPI:Rate limit exceeded"),
    TimeoutError("read timed out"),
    ConnectionResetError("Connection reset by peer"),
    ConnectionError("boom"),
    RuntimeError("EService:Unavailable"),
    RuntimeError("502 Bad Gateway"),
])
def test_temporary_problems_are_recognized(exc):
    assert is_transient_exchange_error(exc)


@pytest.mark.parametrize("exc", [
    ValueError("Follow-up sell is not a confirmed bot sale"),
    ValueError("Closed trailing sell has unfilled remainder; manual reconciliation required"),
    RuntimeError("Insufficient balance or precision mismatch"),
    KeyError("buy-1"),
    RuntimeError("EOrder:Insufficient funds"),
    RuntimeError("EGeneral:Invalid arguments"),
    None,
])
def test_real_errors_are_not_treated_as_temporary(exc):
    assert not is_transient_exchange_error(exc)


def test_the_cause_chain_is_inspected():
    try:
        try:
            raise TimeoutError("read timed out")
        except TimeoutError as inner:
            raise RuntimeError("wrapper") from inner
    except RuntimeError as outer:
        assert is_transient_exchange_error(outer)


# ---- fixtures -----------------------------------------------------------------------
@pytest.fixture(autouse=True)
def investment_limit():
    with patch.object(GridHODLDynamicTrailingStrategy, "_max_investment_reached",
                      new_callable=PropertyMock, create=True, return_value=False) as mock:
        yield mock


@pytest.fixture
def clock():
    state = {"t": 1000.0}
    with patch.object(module, "monotonic", lambda: state["t"]):
        yield state


def _held(buy_txid="OBUY-HELD", entry="44224", phase=SellPhase.WATCHING):
    entry = Decimal(entry)
    return SimpleNamespace(
        trailing=SimpleNamespace(buy_txid=buy_txid, entry_price=entry),
        sell=SimpleNamespace(phase=phase, requested_volume=Decimal("0.00022612"),
                             executed_volume=Decimal(0), exchange_txid=None),
    )


def _strategy(*, open_buys=4, open_buy_prices=(43356.8, 42506.6, 41673.1, 40855.9),
              held=(), ticker=44224.0, balance=100.0):
    s = object.__new__(GridHODLDynamicTrailingStrategy)
    s._config = SimpleNamespace(
        name="Dynamic Trailing BTC/EUR", dry_run=False, userref=42, interval=0.02,
        n_open_buy_orders=5, amount_per_grid=10, base_currency="BTC", quote_currency="EUR",
    )
    s._ticker = ticker
    s._event_bus = Mock()
    s._exchange_domain = SimpleNamespace(BUY="buy", SELL="sell", CLOSED="closed")
    s._rest_api = Mock()
    s._rest_api.rest_altname = "XBTEUR"
    s._rest_api.get_order_with_retry.return_value = SimpleNamespace(
        txid=SELL, status="closed", side="sell", pair="XBTEUR", ordertype="trailing-stop",
        userref=42, client_order_id=None, price=45088.0, vol_exec=0.00023133,
    )
    s._rest_api.get_pair_balance.return_value = SimpleNamespace(quote_available=balance)
    s._rest_api.create_order.return_value = SimpleNamespace(txid="ONEWBUY-1")
    s._trailing_market = Mock(allow_live_orders=True)

    sold = SimpleNamespace(
        trailing=SimpleNamespace(buy_txid="OBUY-OLD", entry_price=Decimal("43000")),
        sell=SimpleNamespace(phase=SellPhase.FILLED, exchange_txid=SELL, buy_txid="OBUY-OLD",
                             requested_volume=Decimal("0.00023133"),
                             executed_volume=Decimal("0.00023133")),
    )
    s._positions = [sold, *held]
    s._trailing_repository = Mock()
    s._trailing_repository.list_positions.side_effect = lambda: [(p, 1) for p in s._positions]
    s._trailing_repository.get.return_value = (sold, 1)

    s._followup_buys = Mock()
    s._followup_buys.list_uncertain.return_value = []
    s._followup_buys.list_ready.return_value = [{"sell_txid": SELL, "buy_txid": "OBUY-OLD"}]
    s._followup_buys.claim.return_value = True
    s._followup_buys.complete.side_effect = lambda *_: s._followup_buys.list_ready.configure_mock(return_value=[])

    s._orderbook_table = Mock()
    s._orderbook_table.count.return_value = open_buys
    s._amount_per_grid_plus_fee = 10.03
    s._get_current_buy_prices = Mock(return_value=list(open_buy_prices))

    def buy_price(last_price):
        price = float(last_price) / 1.02
        return s._ticker / 1.02 if price > s._ticker else price

    s._get_buy_order_price = buy_price
    s.new_buy_order = Mock(side_effect=lambda order_price, submit: submit(
        ordertype="limit", side="buy", volume=0.0002, price=order_price,
    ))
    return s


def _published(strategy):
    return [call.kwargs["data"]["message"] for call in strategy._event_bus.publish.call_args_list]


# ---- no polling while a follow-up waits -----------------------------------------------
def test_a_full_grid_never_asks_kraken_about_a_waiting_follow_up(clock):
    s = _strategy(open_buys=5)
    for _ in range(200):
        s._process_followup_buys()
    s._rest_api.get_order_with_retry.assert_not_called()
    s._rest_api.get_pair_balance.assert_not_called()
    s.new_buy_order.assert_not_called()


def test_a_reached_investment_limit_also_stays_local(clock, investment_limit):
    investment_limit.return_value = True
    s = _strategy(open_buys=4)
    for _ in range(200):
        s._process_followup_buys()
    s._rest_api.get_order_with_retry.assert_not_called()
    s.new_buy_order.assert_not_called()


def test_a_free_slot_places_exactly_one_follow_up_after_one_lookup(clock):
    s = _strategy()
    for _ in range(5):
        s._process_followup_buys()
    assert s._rest_api.get_order_with_retry.call_count == 1
    s.new_buy_order.assert_called_once()
    s._rest_api.create_order.assert_called_once()
    assert s._rest_api.create_order.call_args.kwargs["userref"] is None
    assert s._rest_api.create_order.call_args.kwargs["client_order_id"]
    s._followup_buys.complete.assert_called_once_with(SELL, "ONEWBUY-1")
    assert any("Folgekauf gesetzt" in m for m in _published(s))


def test_the_buy_price_comes_from_the_sale_and_is_capped_by_the_market(clock):
    s = _strategy(ticker=44224.0)  # 45088 / 1.02 = 44203.9, below the market
    s._process_followup_buys()
    assert s._rest_api.create_order.call_args.kwargs["price"] == pytest.approx(45088.0 / 1.02)
    s2 = _strategy(ticker=43000.0, open_buy_prices=())  # sale price above the market: capped
    s2._process_followup_buys()
    assert s2._rest_api.create_order.call_args.kwargs["price"] == pytest.approx(43000.0 / 1.02)


# ---- no second buy next to the one that just filled ------------------------------------
def test_a_follow_up_is_not_placed_next_to_a_buy_that_just_filled(clock):
    # The buy at 44224 just filled and is an unsold position; the follow-up of an older
    # sale would be placed at 44204, 0.05 % away: the same order twice.
    held = _held(entry="44224")
    s = _strategy(held=[held])
    for _ in range(200):
        s._process_followup_buys()
    s.new_buy_order.assert_not_called()
    s._followup_buys.claim.assert_not_called()
    s._rest_api.create_order.assert_not_called()
    assert s._rest_api.get_order_with_retry.call_count == 1  # looked up once, then cached
    s._rest_api.get_pair_balance.assert_not_called()

    held.sell.phase = SellPhase.FILLED  # the position was sold: the way is free
    s._process_followup_buys()
    s.new_buy_order.assert_called_once()
    assert s._rest_api.get_order_with_retry.call_count == 1


def test_a_follow_up_is_not_placed_next_to_an_open_buy_order(clock):
    s = _strategy(open_buy_prices=(44300.0, 43356.8, 42506.6, 41673.1))
    s._process_followup_buys()
    s.new_buy_order.assert_not_called()


# The follow-up price is 45088 / 1.02 = 44203.9; the limit is half an interval = 1 %.
@pytest.mark.parametrize("entry, blocked", [
    ("44204", True),    # same price
    ("44646", True),    # price is 0.99 % below this entry: inside the limit
    ("44700", False),   # price is 1.11 % below this entry: outside
    ("43500", False),   # price is 1.62 % above this entry: outside
    ("43800", True),    # price is 0.92 % above this entry: inside
])
def test_the_distance_rule_is_half_a_grid_interval(clock, entry, blocked):
    s = _strategy(held=[_held(entry=entry)], open_buy_prices=())
    s._process_followup_buys()
    assert (s.new_buy_order.call_count == 0) is blocked


def test_sold_positions_do_not_block_a_follow_up(clock):
    s = _strategy(held=[_held(entry="44204", phase=SellPhase.FILLED)])
    s._process_followup_buys()
    s.new_buy_order.assert_called_once()


# ---- balance ---------------------------------------------------------------------------
def test_a_missing_balance_is_rechecked_every_30_seconds_not_every_tick(clock):
    s = _strategy(balance=5.0)
    for _ in range(50):
        s._process_followup_buys()
    assert s._rest_api.get_pair_balance.call_count == 1
    s.new_buy_order.assert_not_called()
    clock["t"] += 31
    s._process_followup_buys()
    assert s._rest_api.get_pair_balance.call_count == 2
    s._rest_api.get_pair_balance.return_value = SimpleNamespace(quote_available=100.0)
    clock["t"] += 31
    s._process_followup_buys()
    s.new_buy_order.assert_called_once()
    assert s._rest_api.get_order_with_retry.call_count == 1


# ---- temporary errors inside the follow-up -----------------------------------------------
def test_a_rate_limit_while_checking_the_sale_pauses_instead_of_failing(clock):
    s = _strategy()
    s._rest_api.get_order_with_retry.side_effect = KrakenApiLimitExceededError(LIMIT_TEXT)
    s._process_followup_buys()  # must not raise
    assert s._rest_api.get_order_with_retry.call_count == 1
    assert s._transient_pause_until == pytest.approx(1030.0)
    (message,) = _published(s)
    assert "vorübergehend" in message
    for _ in range(50):  # inside the pause nothing is asked
        s._process_followup_buys()
    assert s._rest_api.get_order_with_retry.call_count == 1
    clock["t"] += 31
    s._rest_api.get_order_with_retry.side_effect = None
    s._process_followup_buys()
    s.new_buy_order.assert_called_once()


def test_the_warning_in_telegram_comes_at_most_once_per_hour(clock):
    s = _strategy()
    s._rest_api.get_order_with_retry.side_effect = KrakenApiLimitExceededError(LIMIT_TEXT)
    for step in (0, 100, 200):
        clock["t"] = 1000.0 + step
        s._process_followup_buys()
    assert len(_published(s)) == 1
    clock["t"] = 1000.0 + 3700
    s._process_followup_buys()
    assert len(_published(s)) == 2


def test_a_rate_limit_after_the_claim_still_fails_closed(clock):
    s = _strategy()
    s._followup_buys.claim.side_effect = lambda txid: (
        s._followup_buys.list_uncertain.configure_mock(return_value=[{"sell_txid": txid}]) or True
    )
    s._rest_api.create_order.side_effect = KrakenApiLimitExceededError(LIMIT_TEXT)
    with pytest.raises(KrakenApiLimitExceededError):
        s._process_followup_buys()
    assert getattr(s, "_transient_pause_until", 0.0) == 0.0  # no silent retry while the buy is in doubt


def test_real_errors_in_the_follow_up_still_propagate(clock):
    s = _strategy()
    s._rest_api.get_order_with_retry.return_value = SimpleNamespace(
        txid=SELL, status="open", side="sell", pair="XBTEUR", ordertype="trailing-stop",
        userref=42, client_order_id=None, price=45088.0, vol_exec=0.0,
    )
    with pytest.raises(ValueError, match="not a confirmed bot sale"):
        s._process_followup_buys()


# ---- on_message ----------------------------------------------------------------------------
def _running(held=()):
    s = _strategy(held=held)
    s._ready_to_trade = True
    s._status_interval = 0
    s._next_recovery_check = float("inf")
    s._state_machine = StateMachine(initial_state=States.RUNNING)
    s._rest_api.ws_symbol = "BTC/EUR"
    s._trailing_service = Mock()
    s._submit_triggered_sells = Mock()
    s._process_followup_buys = Mock()
    return s


def _ticker(price=44000.0):
    return SimpleNamespace(channel="ticker", ticker_data=SimpleNamespace(symbol="BTC/EUR", last=price))


def _deliver(strategy, message):
    with patch("infinity_grid.strategies.grid_hodl.GridHODLStrategy.on_message"):
        strategy.on_message(message)


def test_a_rate_limit_in_on_message_keeps_the_bot_running(clock):
    s = _running()
    s._submit_triggered_sells.side_effect = KrakenApiLimitExceededError(LIMIT_TEXT)
    _deliver(s, _ticker())
    assert s._state_machine.state == States.RUNNING
    assert s._submit_triggered_sells.call_count == 1
    for _ in range(20):  # inside the pause the trailing processing is skipped
        _deliver(s, _ticker())
    assert s._submit_triggered_sells.call_count == 1
    clock["t"] += 31
    s._submit_triggered_sells.side_effect = None
    _deliver(s, _ticker())
    assert s._submit_triggered_sells.call_count == 2
    assert s._state_machine.state == States.RUNNING


@pytest.mark.parametrize("held_phase", [SellPhase.UNKNOWN, SellPhase.SUBMITTING])
def test_a_rate_limit_with_a_sale_in_doubt_still_stops_the_bot(clock, held_phase):
    s = _running(held=[_held(phase=held_phase)])
    s._submit_triggered_sells.side_effect = KrakenApiLimitExceededError(LIMIT_TEXT)
    _deliver(s, _ticker())
    assert s._state_machine.state == States.ERROR


def test_a_rate_limit_with_an_uncertain_follow_up_still_stops_the_bot(clock):
    s = _running()
    s._followup_buys.list_uncertain.return_value = [{"sell_txid": SELL}]
    s._submit_triggered_sells.side_effect = KrakenApiLimitExceededError(LIMIT_TEXT)
    _deliver(s, _ticker())
    assert s._state_machine.state == States.ERROR


def test_a_real_error_in_on_message_still_stops_the_bot(clock):
    s = _running()
    s._submit_triggered_sells.side_effect = ValueError("Invalid cumulative trailing sell volume")
    _deliver(s, _ticker())
    assert s._state_machine.state == States.ERROR


def test_an_unverifiable_state_is_treated_as_unsafe(clock):
    s = _running()
    s._submit_triggered_sells.side_effect = KrakenApiLimitExceededError(LIMIT_TEXT)
    s._followup_buys.list_uncertain.side_effect = RuntimeError("database unavailable")
    _deliver(s, _ticker())
    assert s._state_machine.state == States.ERROR
