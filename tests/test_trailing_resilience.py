"""Rate limits must not shut the bot down, a waiting follow-up buy must not poll Kraken,
and follow-up buys must keep one grid step away from every other buy.

Live cases:
* a follow-up buy waited for a free grid slot and asked Kraken about its sale on every
  ticker update until the API rate limit stopped the bot;
* three sales at 1494.47, 1497.80 and 1499.30 produced three follow-up buys at 1465.17,
  1468.43 and 1469.90, 0.1 to 0.3 % apart.
"""
import math
from decimal import ROUND_DOWN, Decimal
from types import SimpleNamespace
from unittest.mock import Mock, PropertyMock, patch

import pytest

from infinity_grid.core.state_machine import StateMachine, States
from infinity_grid.strategies import grid_hodl_dynamic_trailing as module
from infinity_grid.strategies.grid_hodl_dynamic_trailing import (
    FOLLOWUP_MAX_SHIFT,
    GridHODLDynamicTrailingStrategy,
)
from infinity_grid.strategies.trailing_errors import is_transient_exchange_error
from infinity_grid.strategies.trailing_execution import SellPhase

SELL = "OSELL-0"
LIMIT_TEXT = "API rate limit exceeded. Please check your rate limits.\nDetails: {'error': ['EAPI:Rate limit exceeded']}"
NATURAL = 45088.0 / 1.02  # follow-up price of the default sale: 44203.92
STEP = 1.02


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


def _strategy(*, open_buys=4, open_buy_prices=(), held=(), ticker=44224.0, balance=100.0,
              sales=((SELL, 45088.0),), track=True):
    """A strategy with one finished sale per entry of ``sales`` (txid, sale price).

    ``track`` mimics the order book: a placed follow-up shows up as an open buy.
    """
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
    s._rest_api.get_pair_balance.return_value = SimpleNamespace(quote_available=balance)
    s._rest_api.create_order.return_value = SimpleNamespace(txid="ONEWBUY-1")
    s._rest_api.truncate.side_effect = lambda *, amount, amount_type: format(
        Decimal(str(amount)).quantize(Decimal("0.01"), rounding=ROUND_DOWN), "f",
    )
    s._trailing_market = Mock(allow_live_orders=True)

    s._orders = {}
    solds, handoffs = [], []
    for index, (sell_txid, sell_price) in enumerate(sales):
        buy_txid = f"OBUY-OLD-{index}"
        s._orders[sell_txid] = SimpleNamespace(
            txid=sell_txid, status="closed", side="sell", pair="XBTEUR", ordertype="trailing-stop",
            userref=42, client_order_id=None, price=sell_price, vol_exec=0.00023133,
        )
        solds.append(SimpleNamespace(
            trailing=SimpleNamespace(buy_txid=buy_txid, entry_price=Decimal("43000")),
            sell=SimpleNamespace(phase=SellPhase.FILLED, exchange_txid=sell_txid, buy_txid=buy_txid,
                                 requested_volume=Decimal("0.00023133"),
                                 executed_volume=Decimal("0.00023133")),
        ))
        handoffs.append({"sell_txid": sell_txid, "buy_txid": buy_txid})
    s._positions = [*solds, *held]
    s._lookup = lambda *, txid, **_: s._orders[txid]
    s._rest_api.get_order_with_retry.side_effect = s._lookup
    s._trailing_repository = Mock()
    s._trailing_repository.list_positions.side_effect = lambda: [(p, 1) for p in s._positions]
    s._trailing_repository.get.side_effect = lambda buy_txid: next(
        ((p, 1) for p in s._positions if p.trailing.buy_txid == buy_txid), None,
    )

    s._ready = handoffs
    s._followup_buys = Mock()
    s._followup_buys.list_uncertain.return_value = []
    s._followup_buys.list_ready.side_effect = lambda: list(s._ready)
    s._followup_buys.claim.return_value = True
    s._followup_buys.complete.side_effect = lambda sell_txid, _txid: setattr(
        s, "_ready", [h for h in s._ready if h["sell_txid"] != sell_txid],
    )

    s._open_prices = list(open_buy_prices)
    s._placed = []
    s._orderbook_table = Mock()
    s._orderbook_table.count.side_effect = lambda **_: open_buys + len(s._placed)
    s._amount_per_grid_plus_fee = 10.03
    s._get_current_buy_prices = lambda: iter(list(s._open_prices))

    def buy_price(last_price):
        price = float(last_price) / STEP
        return s._ticker / STEP if price > s._ticker else price

    def place(order_price, submit):
        submit(ordertype="limit", side="buy", volume=0.0002, price=order_price)
        s._placed.append(order_price)
        if track:
            s._open_prices.append(order_price)

    s._get_buy_order_price = buy_price
    s.new_buy_order = Mock(side_effect=place)
    return s


def _published(strategy):
    return [call.kwargs["data"]["message"] for call in strategy._event_bus.publish.call_args_list]


def _placed_prices(strategy):
    return [call.kwargs["price"] for call in strategy._rest_api.create_order.call_args_list]


def _ratio(a, b):
    return max(a, b) / min(a, b)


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
    assert _placed_prices(s) == [pytest.approx(NATURAL)]
    s2 = _strategy(ticker=43000.0)  # sale price above the market: capped
    s2._process_followup_buys()
    assert _placed_prices(s2) == [pytest.approx(43000.0 / 1.02)]


# ---- spacing: one full grid step from every other buy ----------------------------------
def test_follow_ups_from_simultaneous_sales_are_staggered_one_grid_step_apart(clock):
    # The live case: three sales at almost the same price.
    s = _strategy(open_buys=0, ticker=1500.0,
                  sales=(("OS-1", 1494.47), ("OS-2", 1497.80), ("OS-3", 1499.30)))
    s._process_followup_buys()
    placed = _placed_prices(s)
    assert len(placed) == 3
    assert placed[0] == pytest.approx(1494.47 / STEP)       # the first one keeps its natural price
    assert _ratio(placed[0], placed[1]) >= 1.0199
    assert _ratio(placed[1], placed[2]) >= 1.0199
    assert s._followup_buys.complete.call_count == 3
    assert not s._ready


def test_every_pair_of_buys_stays_one_grid_step_apart_even_for_a_big_cluster(clock):
    sales = tuple((f"OS-{i}", 1490.0 + i * 0.4) for i in range(5))
    s = _strategy(open_buys=0, ticker=1500.0, sales=sales)
    s._process_followup_buys()
    placed = _placed_prices(s)
    assert len(placed) == 5
    for i, a in enumerate(placed):
        for b in placed[i + 1:]:
            assert _ratio(a, b) >= 1.0199, (a, b)


def test_a_follow_up_still_counts_the_order_that_the_order_book_does_not_list_yet(clock):
    # Kraken REST lags: the order book does not show the first follow-up when the second is placed.
    s = _strategy(open_buys=0, ticker=1500.0, track=False,
                  sales=(("OS-1", 1494.47), ("OS-2", 1497.80)))
    s._process_followup_buys()
    first, second = _placed_prices(s)
    assert _ratio(first, second) >= 1.0199


def test_the_recent_follow_up_guard_expires(clock):
    s = _strategy(open_buys=0, ticker=1500.0, track=False, sales=(("OS-1", 1494.47),))
    s._process_followup_buys()
    assert s._followup_recent
    clock["t"] += 121
    assert s._followup_obstacles() == []
    assert not s._followup_recent


def test_a_follow_up_next_to_a_buy_that_just_filled_moves_one_grid_step_down(clock):
    held = _held(entry="44224")  # a position at 44224, the natural price is 44203.9
    s = _strategy(held=[held])
    for _ in range(200):
        s._process_followup_buys()
    (price,) = _placed_prices(s)
    assert price == pytest.approx(44224 / STEP, abs=0.01)
    assert _ratio(price, 44224) >= 1.0199
    assert s._rest_api.get_order_with_retry.call_count == 1  # looked up once, then cached
    s._followup_buys.claim.assert_called_once()


def test_a_follow_up_next_to_an_open_buy_order_moves_down_past_every_close_rung(clock):
    rungs = (44300.0, 43356.8, 42506.6, 41673.1)
    s = _strategy(open_buy_prices=rungs)
    s._process_followup_buys()
    (price,) = _placed_prices(s)
    assert price < min(rungs)
    for rung in rungs:
        assert _ratio(price, rung) >= 1.0199


# natural price 44203.92; one grid step is 1.98 % after the tolerance
@pytest.mark.parametrize("entry, moved", [
    ("44204", True),   # same price
    ("44646", True),   # 1.0 % away
    ("44700", True),   # 1.1 % away: allowed before, too close now
    ("43500", True),   # 1.6 % away
    ("45500", False),  # 2.9 % away
    ("43000", False),  # 2.8 % away
])
def test_the_distance_rule_is_one_full_grid_step(clock, entry, moved):
    s = _strategy(held=[_held(entry=entry)])
    s._process_followup_buys()
    (price,) = _placed_prices(s)
    assert (price != pytest.approx(NATURAL)) is moved


def test_exact_grid_spacing_is_not_too_close(clock):
    # A neighbour exactly one grid step above the natural price: nothing to move.
    s = _strategy(open_buy_prices=(NATURAL * STEP,))
    s._process_followup_buys()
    assert _placed_prices(s) == [pytest.approx(NATURAL)]
    s._rest_api.truncate.assert_not_called()


def test_a_follow_up_that_is_free_keeps_its_price_untouched(clock):
    s = _strategy(open_buy_prices=(30000.0, 60000.0))
    s._process_followup_buys()
    assert _placed_prices(s) == [pytest.approx(NATURAL)]
    s._rest_api.truncate.assert_not_called()
    (message,) = _published(s)
    assert "Verschoben" not in message


def test_sold_positions_do_not_count_as_neighbours(clock):
    s = _strategy(held=[_held(entry="44204", phase=SellPhase.FILLED)])
    s._process_followup_buys()
    assert _placed_prices(s) == [pytest.approx(NATURAL)]


def test_a_moved_follow_up_says_why_in_telegram(clock):
    s = _strategy(held=[_held(entry="44224")])
    s._process_followup_buys()
    (message,) = _published(s)
    assert "Folgekauf gesetzt" in message
    assert "Verschoben von 44203.92 EUR" in message
    assert "unverkaufter Position bei 44224.00" in message


def test_a_follow_up_that_would_land_far_below_the_market_waits_instead(clock):
    # 25 rungs, one grid step apart, from just below the natural price downwards.
    rungs = tuple(NATURAL * 0.999 / STEP ** k for k in range(25))
    s = _strategy(open_buy_prices=rungs)
    for _ in range(100):
        s._process_followup_buys()
    s._rest_api.create_order.assert_not_called()
    s.new_buy_order.assert_not_called()
    s._followup_buys.claim.assert_not_called()
    assert s._rest_api.get_order_with_retry.call_count == 1
    assert FOLLOWUP_MAX_SHIFT == 0.30
    assert s._ready  # still waiting, not dropped


def test_the_search_for_a_free_price_always_terminates(clock):
    rungs = tuple(NATURAL * 1.001 / STEP ** k for k in range(60))
    s = _strategy(open_buy_prices=rungs)
    price, reason = s._spaced_followup_price(NATURAL)
    assert price is None and reason is not None


def test_distance_uses_log_ratio_so_both_sides_count_the_same(clock):
    s = _strategy()
    for factor in (1.0, 1.01, 1.015, 1 / 1.015):
        s._open_prices = [NATURAL * factor]
        price, reason = s._spaced_followup_price(NATURAL)
        assert reason is not None
        assert price < NATURAL * factor or price < NATURAL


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
    s._rest_api.get_order_with_retry.side_effect = s._lookup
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
    s._orders[SELL] = SimpleNamespace(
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
