"""Live gate: real orders need a non-dry-run config AND the Compose live marker."""
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from infinity_grid.exceptions import BotStateError
from infinity_grid.strategies.grid_hodl_dynamic_trailing import GridHODLDynamicTrailingStrategy
from infinity_grid.strategies.trailing_live_gate import LIVE_ORDERS_ENV, live_orders_enabled

COMPOSE = Path(__file__).resolve().parents[1] / "docker-compose.yaml"


def _strategy(*, dry_run=False, ticker=41600.0, amount=3.0, ordermin="0.00005"):
    strategy = object.__new__(GridHODLDynamicTrailingStrategy)
    strategy._config = SimpleNamespace(
        dry_run=dry_run, userref=42, interval=0.02, amount_per_grid=amount,
        base_currency="BTC", quote_currency="EUR",
        profit_target_percent=4.0, trailing_distance_percent=0.5,
    )
    strategy._rest_api = Mock()
    strategy._rest_api.get_asset_pair_info.return_value = SimpleNamespace(ordermin=ordermin)
    strategy._trailing_service = Mock()
    strategy._trailing_market = None
    strategy._ticker = ticker
    return strategy


@pytest.mark.parametrize("dry_run, env, expected", [
    (False, {LIVE_ORDERS_ENV: "enabled"}, True),
    (True, {LIVE_ORDERS_ENV: "enabled"}, False),
    (None, {LIVE_ORDERS_ENV: "enabled"}, False),
    (False, {}, False),
    (False, {LIVE_ORDERS_ENV: "true"}, False),
    (False, {LIVE_ORDERS_ENV: "1"}, False),
    (False, {LIVE_ORDERS_ENV: ""}, False),
])
def test_gate_requires_both_keys(dry_run, env, expected):
    assert live_orders_enabled(SimpleNamespace(dry_run=dry_run), env) is expected


def test_gate_rejects_missing_or_foreign_config():
    env = {LIVE_ORDERS_ENV: "enabled"}
    assert live_orders_enabled(None, env) is False
    assert live_orders_enabled(Mock(), env) is False


def test_strategy_stays_locked_without_marker(monkeypatch):
    monkeypatch.delenv(LIVE_ORDERS_ENV, raising=False)
    strategy = _strategy()
    assert not strategy._grid_order_writes_allowed()
    assert strategy._trailing_market is None
    strategy._rest_api.create_order.assert_not_called()


def test_strategy_stays_locked_in_dry_run_even_with_marker(monkeypatch):
    monkeypatch.setenv(LIVE_ORDERS_ENV, "enabled")
    strategy = _strategy(dry_run=True)
    assert not strategy._grid_order_writes_allowed()
    assert strategy._trailing_market is None


def test_strategy_unlocks_with_both_keys(monkeypatch):
    monkeypatch.setenv(LIVE_ORDERS_ENV, "enabled")
    strategy = _strategy()
    assert strategy._grid_order_writes_allowed()
    assert strategy._trailing_market.allow_live_orders is True


@pytest.mark.parametrize("marker, expected", [("enabled", True), (None, False)])
def test_submit_path_builds_gateway_from_gate(monkeypatch, marker, expected):
    if marker is None:
        monkeypatch.delenv(LIVE_ORDERS_ENV, raising=False)
    else:
        monkeypatch.setenv(LIVE_ORDERS_ENV, marker)
    strategy = _strategy()
    strategy._trailing_repository = Mock()
    strategy._trailing_repository.list_positions.return_value = []
    strategy._submit_triggered_sells()
    assert strategy._trailing_market.allow_live_orders is expected
    strategy._rest_api.create_order.assert_not_called()


def test_live_size_check_accepts_default_stake():
    _strategy()._validate_live_order_size()


def test_live_size_check_refuses_below_ordermin():
    strategy = _strategy(ordermin="0.0001")
    with pytest.raises(BotStateError, match="INFINITY_GRID_RUN_AMOUNT_PER_GRID"):
        strategy._validate_live_order_size()


def test_live_size_check_fails_closed_without_ordermin():
    strategy = _strategy(ordermin=None)
    with pytest.raises(BotStateError):
        strategy._validate_live_order_size()


def _stub_recovery(strategy):
    strategy._recover_uncertain_orders = Mock()
    strategy._reconcile_confirmed_sells = Mock()
    strategy._register_completed_followups = Mock()


def test_startup_recovery_checks_size_only_in_live(monkeypatch):
    monkeypatch.delenv(LIVE_ORDERS_ENV, raising=False)
    strategy = _strategy(ordermin="0.0001")
    _stub_recovery(strategy)
    strategy._recover_before_grid_sync()
    strategy._rest_api.get_asset_pair_info.assert_not_called()
    strategy._recover_uncertain_orders.assert_called_once()

    monkeypatch.setenv(LIVE_ORDERS_ENV, "enabled")
    strategy = _strategy(ordermin="0.0001")
    _stub_recovery(strategy)
    with pytest.raises(BotStateError):
        strategy._recover_before_grid_sync()
    strategy._recover_uncertain_orders.assert_not_called()


def test_compose_keeps_dry_run_default_and_gates_live_branch():
    text = COMPOSE.read_text()
    assert 'command: ["dry-run"]' in text
    assert text.count("export INFINITY_GRID_TRAILING_LIVE_ORDERS=enabled") == 1
    assert text.count("--skip-permission-check") == 1
    assert text.count("--dry-run") == 1
    assert "exec infinity-grid run ;;" in text
