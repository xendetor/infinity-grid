"""Hourly Telegram status: interval parsing, message content, scheduling, isolation."""
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, PropertyMock, patch

import pytest

from infinity_grid.strategies import grid_hodl_dynamic_trailing as module
from infinity_grid.strategies.grid_hodl_dynamic_trailing import GridHODLDynamicTrailingStrategy
from infinity_grid.strategies.trailing_execution import SellPhase
from infinity_grid.strategies.trailing_status import (
    STATUS_INTERVAL_ENV, build_status_message, status_interval_seconds,
)

COMPOSE = (Path(__file__).resolve().parents[1] / "docker-compose.yaml").read_text()


def _pos(phase, entry="40000", requested="0.00025", executed="0"):
    entry = Decimal(entry)
    return SimpleNamespace(
        trailing=SimpleNamespace(entry_price=entry, activation_price=entry * Decimal("1.04")),
        sell=SimpleNamespace(phase=phase, requested_volume=Decimal(requested),
                             executed_volume=Decimal(executed)),
    )


def _message(positions, live=False, ticker=40000.0, open_buys=4, investment=59.8):
    return build_status_message(
        name="Dynamic Trailing BTC/EUR", live=live, ticker=ticker, base="BTC", quote="EUR",
        positions=positions, open_buys=open_buys, investment=investment, max_investment=70,
    )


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


def test_message_with_watching_and_active_positions():
    text = _message([_pos(SellPhase.WATCHING, "40000"), _pos(SellPhase.OPEN, "39000")])
    assert "DRY-RUN" in text and "LIVE" not in text
    assert "Kurs: 40000.00 EUR" in text
    assert "Offene Kauforders: 4" in text
    assert "Positionen: 2 (open: 1, watching: 1)" in text
    assert "0.00050000 BTC" in text
    assert "Engagement: 59.80 / 70.00 EUR" in text
    assert "41600.00 EUR (+4.00 %)" in text
    assert "Aktive Trailing-Verkäufe bei Kraken: 1" in text
    assert "⚠️" not in text
    assert text.splitlines()[-1].startswith("└ ")


def test_message_live_label_and_empty_state():
    text = _message([], live=True, ticker=None)
    assert "LIVE" in text and "DRY-RUN" not in text
    assert "Kurs: noch nicht verfügbar" in text
    assert "Positionen: keine" in text
    assert "Nächstes Ziel" not in text


@pytest.mark.parametrize("phase, warning", [
    (SellPhase.UNKNOWN, "Verkaufsbestätigung unklar"),
    (SellPhase.SUBMITTING, "Verkaufsbestätigung unklar"),
    (SellPhase.CANCELED, "Restmenge"),
    (SellPhase.EXPIRED, "Restmenge"),
])
def test_message_warns_about_unclear_or_blocked_sells(phase, warning):
    assert warning in _message([_pos(phase, executed="0.0001")])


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
    strategy._trailing_repository.list_positions.return_value = [(_pos(SellPhase.WATCHING), 1)]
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
