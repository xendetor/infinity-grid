"""Telegram texts: hourly status per position, sale result, interval and scheduling."""
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, PropertyMock, patch

import pytest

from infinity_grid.strategies import grid_hodl_dynamic_trailing as module
from infinity_grid.strategies.grid_hodl_dynamic_trailing import GridHODLDynamicTrailingStrategy
from infinity_grid.strategies.trailing_execution import SellIntent, SellPhase
from infinity_grid.strategies.trailing_state import TrailingState
from infinity_grid.strategies.trailing_status import (
    MAX_ITEMS_PER_GROUP,
    STATUS_INTERVAL_ENV,
    build_status_message,
    buy_confirmed_message,
    pct_text,
    sale_completed_message,
    status_interval_seconds,
    trailing_started_message,
)

COMPOSE = (Path(__file__).resolve().parents[1] / "docker-compose.yaml").read_text()
LABEL = "Dynamic Trailing BTC/EUR (BTC/EUR)"
FORBIDDEN = set("_*`[<>&")  # special in some Telegram parse modes


def _pos(txid, phase=SellPhase.WATCHING, entry="43000", volume="0.00023133",
         executed="0", sell_txid=None, trail="0.5", target="4.0"):
    """A position built from the real state classes, like the repository returns it."""
    return SimpleNamespace(
        trailing=TrailingState(txid, Decimal(entry), Decimal(target), Decimal(trail)),
        sell=SellIntent(txid, f"ref-{txid}", Decimal(volume), phase, sell_txid, Decimal(executed)),
    )


def _message(positions, live=True, ticker=44100.5, open_buys=4, investment=59.8):
    return build_status_message(
        name="Dynamic Trailing BTC/EUR", live=live, ticker=ticker, base="BTC", quote="EUR",
        positions=positions, open_buys=open_buys, investment=investment, max_investment=70,
    )


def _block(text, txid):
    """The lines that belong to one position, starting at its buy order line."""
    lines = text.splitlines()
    start = next(i for i, line in enumerate(lines) if f"Kauf-Order {txid}" in line)
    end = start + 1
    while end < len(lines) and lines[end].startswith("   "):
        end += 1
    return "\n".join(lines[start:end])


# ---- interval --------------------------------------------------------------------
@pytest.mark.parametrize("env, expected", [
    ({}, 3600.0),
    ({STATUS_INTERVAL_ENV: "900"}, 900.0),
    ({STATUS_INTERVAL_ENV: "30"}, 60.0),
    ({STATUS_INTERVAL_ENV: "0"}, 0.0),
    ({STATUS_INTERVAL_ENV: "-5"}, 0.0),
    ({STATUS_INTERVAL_ENV: "abc"}, 3600.0),
    ({STATUS_INTERVAL_ENV: "nan"}, 3600.0),
    ({STATUS_INTERVAL_ENV: "inf"}, 3600.0),
    ({STATUS_INTERVAL_ENV: " "}, 3600.0),
])
def test_interval_parsing(env, expected):
    assert status_interval_seconds(env) == expected


# ---- hourly status: which buy waits for which trailing value --------------------------
def test_every_waiting_buy_is_listed_with_its_own_trailing_start():
    text = _message([
        _pos("OBEEUP-CYBKU-HTDJUN", entry="43000"),
        _pos("OUBCZG-OSE5R-6X46MV", entry="42100"),
    ])
    first = _block(text, "OBEEUP-CYBKU-HTDJUN")
    assert "gekauft bei 43000.00 EUR" in first
    assert "Trailing-Start bei 44720.00 EUR (+4 %)" in first
    second = _block(text, "OUBCZG-OSE5R-6X46MV")
    assert "gekauft bei 42100.00 EUR" in second
    assert "Trailing-Start bei 43784.00 EUR (+4 %)" in second
    assert "0.00023133 BTC" in first


def test_waiting_buys_show_the_distance_to_the_start_nearest_first():
    text = _message([
        _pos("FAR", entry="43000"),     # start 44720, 1.40 % above 44100.5
        _pos("NEAR", entry="42500"),    # start 44200, 0.23 % above
    ], ticker=44100.5)
    assert text.index("Kauf-Order NEAR") < text.index("Kauf-Order FAR")
    assert "noch 0.23 % bis zum Start" in _block(text, "NEAR")
    assert "noch 1.40 % bis zum Start" in _block(text, "FAR")
    assert "Kurs +2.56 % zum Einstieg" in _block(text, "FAR")


def test_a_reached_start_is_reported_instead_of_a_negative_distance():
    text = _message([_pos("A", entry="42000")], ticker=44100.5)  # start 43680
    assert "Start erreicht, Verkauf folgt" in _block(text, "A")
    assert "noch" not in _block(text, "A")


def test_triggered_position_has_its_own_section():
    text = _message([_pos("T1", phase=SellPhase.TRIGGERED, entry="44000")])
    assert "🔔 Trailing-Start erreicht" in text
    assert "Trailing-Start bei 45760.00 EUR erreicht" in _block(text, "T1")


def test_active_trailing_shows_buy_order_sell_order_and_distance():
    text = _message([_pos("B1", phase=SellPhase.OPEN, entry="41000", sell_txid="OTRAIL-AAAAA")])
    assert "📈 Trailing aktiv bei Kraken" in text
    block = _block(text, "B1")
    assert "Verkaufs-Order OTRAIL-AAAAA" in block
    assert "gekauft bei 41000.00 EUR" in block
    assert "Abstand 0.5 %" in block
    assert "Kurs +7.56 % zum Einstieg" in block


def test_partial_progress_of_an_active_sale_is_shown():
    text = _message([_pos("B2", phase=SellPhase.PARTIALLY_FILLED, executed="0.0001", sell_txid="OT")])
    assert "Bereits verkauft: 0.0001 von 0.00023133 BTC" in _block(text, "B2")


def test_sold_positions_are_counted_but_not_listed():
    text = _message([
        _pos("W", entry="43000"),
        _pos("DONE", phase=SellPhase.FILLED, entry="39000", sell_txid="OS", executed="0.00023133"),
    ])
    assert "Positionen: 2 (wartend 1, verkauft 1)" in text
    assert "Kauf-Order DONE" not in text
    assert "gehalten 0.00023133 BTC" in text


@pytest.mark.parametrize("phase, headline", [
    (SellPhase.UNKNOWN, "Verkaufsbestätigung unklar"),
    (SellPhase.SUBMITTING, "Verkaufsbestätigung unklar"),
    (SellPhase.CANCELED, "Restmenge"),
    (SellPhase.EXPIRED, "Restmenge"),
    (SellPhase.REJECTED, "Restmenge"),
])
def test_unclear_or_blocked_sales_name_the_buy_order(phase, headline):
    sell_txid = "OT" if phase in (SellPhase.CANCELED, SellPhase.EXPIRED) else None
    text = _message([_pos("BAD", phase=phase, executed="0.0001", sell_txid=sell_txid)])
    assert headline in text
    assert "Kauf-Order BAD" in text


def test_no_positions_and_no_price():
    text = _message([], live=False, ticker=None, open_buys=5, investment=50)
    assert text.startswith("📊 Dynamic Trailing BTC/EUR (BTC/EUR), DRY-RUN")
    assert "Kurs: noch nicht verfügbar" in text
    assert "Positionen: keine" in text
    assert "Engagement: 50.00 / 70.00 EUR" in text
    assert "Kauf-Order" not in text


def test_long_lists_are_capped_per_group():
    many = [_pos(f"W{i:02d}", entry=str(40000 + i)) for i in range(MAX_ITEMS_PER_GROUP + 4)]
    text = _message(many)
    assert text.count("Kauf-Order W") == MAX_ITEMS_PER_GROUP
    assert "… und 4 weitere" in text
    assert len(text) < 4096


# ---- event messages ---------------------------------------------------------------
def test_buy_confirmed_names_the_buy_order_and_its_trailing_start():
    text = buy_confirmed_message(
        label=LABEL, buy_txid="OBEEUP-CYBKU-HTDJUN", entry_price=Decimal("43000"),
        volume=Decimal("0.00023133"), base="BTC", quote="EUR",
        target_percent=4.0, trail_percent=0.5,
    )
    assert "Kauf-Order » OBEEUP-CYBKU-HTDJUN" in text
    assert "Kaufpreis » 43000.00 EUR" in text
    assert "Wartet auf Trailing-Start » 44720.00 EUR (+4 %)" in text
    assert "Trailing-Abstand » 0.5 %" in text


def test_trailing_started_links_both_orders():
    text = trailing_started_message(
        label=LABEL, buy_txid="OBEEUP", sell_txid="OTRAIL", volume=Decimal("0.00023133"),
        entry_price=Decimal("43000"), trail_percent=Decimal("0.5"), ticker=44720.0,
        base="BTC", quote="EUR",
    )
    assert "Kauf-Order » OBEEUP" in text
    assert "Verkaufs-Order » OTRAIL" in text
    assert "Abstand » 0.5 % unter dem Hoch" in text
    assert "44720.00 EUR (+4.00 % zum Einstieg)" in text


def test_sale_result_names_the_buy_order_and_the_exact_gain():
    text = sale_completed_message(
        label=LABEL, buy_txid="OBEEUP-CYBKU-HTDJUN", sell_txid="OTRAIL-AAAAA-BBBBBB",
        volume=Decimal("0.00023133"), entry_price=Decimal("43000"), sell_price=45300.0,
        base="BTC", quote="EUR",
    )
    assert "Kauf-Order » OBEEUP-CYBKU-HTDJUN" in text
    assert "Verkaufs-Order » OTRAIL-AAAAA-BBBBBB" in text
    assert "Kaufpreis » 43000.00 EUR" in text
    assert "Verkaufspreis » 45300.00 EUR" in text
    assert "Gewinn » +5.35 % (+0.53 EUR, brutto, vor Gebühren)" in text


def test_sale_gain_matches_an_independent_calculation():
    entry, sold, volume = Decimal("43012.3"), Decimal("44765.9"), Decimal("0.00031415")
    expected_pct = ((sold / entry) - 1) * 100
    expected_eur = (sold - entry) * volume
    text = sale_completed_message(
        label=LABEL, buy_txid="B", sell_txid="S", volume=volume, entry_price=entry,
        sell_price=sold, base="BTC", quote="EUR",
    )
    assert f"{expected_pct:+.2f} %" in text
    assert f"{expected_eur:+.2f} EUR" in text


def test_a_sale_below_the_entry_shows_a_negative_result():
    text = sale_completed_message(
        label=LABEL, buy_txid="B", sell_txid="S", volume=Decimal("0.001"),
        entry_price=Decimal("43000"), sell_price=42000.0, base="BTC", quote="EUR",
    )
    assert "Gewinn » -2.33 % (-1.00 EUR" in text


def test_a_missing_sell_price_is_not_turned_into_a_gain():
    text = sale_completed_message(
        label=LABEL, buy_txid="B", sell_txid="S", volume=Decimal("0.001"),
        entry_price=Decimal("43000"), sell_price=0, base="BTC", quote="EUR",
    )
    assert "nicht gemeldet" in text
    assert "%" not in text.split("Kaufpreis")[1]


@pytest.mark.parametrize("value, expected", [(4.0, "4"), ("0.50", "0.5"), (Decimal("40"), "40"), (0.5, "0.5")])
def test_percent_text(value, expected):
    assert pct_text(value) == expected


def test_all_texts_are_safe_for_every_telegram_parse_mode():
    texts = [
        _message([_pos("OBEEUP-CYBKU-HTDJUN"), _pos("T", phase=SellPhase.TRIGGERED),
                  _pos("O", phase=SellPhase.OPEN, sell_txid="OTRAIL-AAAAA-BBBBBB"),
                  _pos("U", phase=SellPhase.UNKNOWN), _pos("C", phase=SellPhase.CANCELED, sell_txid="X")]),
        buy_confirmed_message(label=LABEL, buy_txid="OBEEUP-CYBKU-HTDJUN", entry_price=Decimal("43000"),
                              volume=Decimal("0.1"), base="BTC", quote="EUR", target_percent=4.0, trail_percent=0.5),
        trailing_started_message(label=LABEL, buy_txid="B", sell_txid="S", volume=Decimal("0.1"),
                                 entry_price=Decimal("43000"), trail_percent=Decimal("0.5"), ticker=1.0,
                                 base="BTC", quote="EUR"),
        sale_completed_message(label=LABEL, buy_txid="B", sell_txid="S", volume=Decimal("0.1"),
                               entry_price=Decimal("43000"), sell_price=45300.0, base="BTC", quote="EUR"),
    ]
    for text in texts:
        assert not FORBIDDEN & set(text), set(text) & FORBIDDEN


# ---- scheduling inside the strategy ---------------------------------------------------
def _strategy(interval=3600.0, ready=True, dry_run=False):
    strategy = object.__new__(GridHODLDynamicTrailingStrategy)
    strategy._status_interval = interval
    strategy._next_status_at = None
    strategy._ready_to_trade = ready
    strategy._config = SimpleNamespace(
        name="Dynamic Trailing BTC/EUR", dry_run=dry_run, base_currency="BTC",
        quote_currency="EUR", max_investment=70,
    )
    strategy._ticker = 41600.0
    strategy._event_bus = Mock()
    strategy._exchange_domain = SimpleNamespace(BUY="buy")
    strategy._orderbook_table = Mock()
    strategy._orderbook_table.count.return_value = 4
    strategy._trailing_repository = Mock()
    strategy._trailing_repository.list_positions.return_value = [(_pos("OBEEUP-CYBKU-HTDJUN"), 1)]
    return strategy


@pytest.fixture(autouse=True)
def _investment():
    with patch.object(GridHODLDynamicTrailingStrategy, "_investment",
                      new_callable=PropertyMock, return_value=59.8):
        yield


def test_status_is_sent_after_start_then_once_per_interval():
    strategy = _strategy()
    with patch.object(module, "monotonic", side_effect=[1000.0, 1010.0, 4599.0, 4700.0]):
        for _ in range(4):
            strategy._maybe_send_status()
    assert strategy._event_bus.publish.call_count == 2
    channel, = {call.args[0] for call in strategy._event_bus.publish.call_args_list}
    assert channel == "notification"
    message = strategy._event_bus.publish.call_args.kwargs["data"]["message"]
    assert "Dynamic Trailing BTC/EUR" in message and "LIVE" in message
    assert "Kauf-Order OBEEUP-CYBKU-HTDJUN" in message
    assert "Trailing-Start bei 44720.00 EUR (+4 %)" in message


@pytest.mark.parametrize("kwargs", [{"interval": 0}, {"ready": False}])
def test_status_is_silent_when_disabled_or_not_ready(kwargs):
    strategy = _strategy(**kwargs)
    with patch.object(module, "monotonic", side_effect=AssertionError("clock must not be read")):
        strategy._maybe_send_status()
    strategy._event_bus.publish.assert_not_called()


def test_status_failure_never_raises_and_does_not_spam():
    strategy = _strategy()
    strategy._event_bus.publish.side_effect = RuntimeError("telegram unreachable")
    with patch.object(module, "monotonic", side_effect=[1000.0, 1001.0]):
        strategy._maybe_send_status()
        strategy._maybe_send_status()
    assert strategy._event_bus.publish.call_count == 1


def test_instances_without_status_setup_stay_silent():
    strategy = object.__new__(GridHODLDynamicTrailingStrategy)
    strategy._maybe_send_status()


def test_status_runs_before_the_ready_and_state_guards_of_on_message():
    strategy = _strategy(ready=False)
    strategy._maybe_send_status = Mock()
    with patch("infinity_grid.strategies.grid_hodl.GridHODLStrategy.on_message"):
        strategy.on_message(SimpleNamespace(channel="ticker"))
    strategy._maybe_send_status.assert_called_once_with()


def test_compose_passes_telegram_secrets_through_without_values():
    for name in ("INFINITY_GRID_RUN_TELEGRAM_TOKEN", "INFINITY_GRID_RUN_TELEGRAM_CHAT_ID"):
        assert f"      {name}:\n" in COMPOSE
    assert 'INFINITY_GRID_TRAILING_STATUS_INTERVAL_SECONDS: "3600"' in COMPOSE
    assert 'command: ["dry-run"]' in COMPOSE
