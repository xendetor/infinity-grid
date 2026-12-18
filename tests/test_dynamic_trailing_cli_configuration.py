"""CLI contract tests for Dynamic Trailing. No Kraken network access."""
from click.testing import CliRunner

from infinity_grid.core.cli import cli


def test_dynamic_trailing_is_a_cli_strategy(monkeypatch):
    monkeypatch.setenv("INFINITY_GRID_API_PUBLIC_KEY", "placeholder")
    monkeypatch.setenv("INFINITY_GRID_API_SECRET_KEY", "placeholder")
    result = CliRunner().invoke(cli, ["run", "--help"])
    assert result.exit_code == 0, result.output
    assert "GridHODL_DynamicTrailing" in result.output
    assert "--profit-target-percent" in result.output
    assert "--trailing-distance-percent" in result.output


def test_legacy_strategies_remain_selectable(monkeypatch):
    monkeypatch.setenv("INFINITY_GRID_API_PUBLIC_KEY", "placeholder")
    monkeypatch.setenv("INFINITY_GRID_API_SECRET_KEY", "placeholder")
    result = CliRunner().invoke(cli, ["run", "--help"])
    assert result.exit_code == 0, result.output
    for name in ("GridHODL", "GridSell", "cDCA", "SWING"):
        assert name in result.output


def test_invalid_trailing_percentage_is_rejected_before_engine_start(monkeypatch):
    monkeypatch.setenv("INFINITY_GRID_API_PUBLIC_KEY", "placeholder")
    monkeypatch.setenv("INFINITY_GRID_API_SECRET_KEY", "placeholder")
    result = CliRunner().invoke(cli, ["run", "--strategy", "GridHODL_DynamicTrailing", "--name", "test", "--exchange", "Kraken", "--userref", "123", "--base-currency", "BTC", "--quote-currency", "EUR", "--amount-per-grid", "20", "--trailing-distance-percent", "100"])
    assert result.exit_code != 0
    assert "Invalid percentage" in result.output
