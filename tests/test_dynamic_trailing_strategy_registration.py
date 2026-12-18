"""Ensure the new strategy is discoverable without changing legacy mappings."""
from unittest.mock import Mock, patch

import pytest

from infinity_grid.core.engine import BotEngine
from infinity_grid.strategies import (
    CDCAStrategy,
    GridHODLStrategy,
    GridHODLDynamicTrailingStrategy,
    GridSellStrategy,
    SwingStrategy,
)


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("GridHODL_DynamicTrailing", GridHODLDynamicTrailingStrategy),
        ("GridHODL", GridHODLStrategy),
        ("GridSell", GridSellStrategy),
        ("SWING", SwingStrategy),
        ("cDCA", CDCAStrategy),
    ],
)
def test_factory_chooses_expected_strategy(name, expected):
    engine = object.__new__(BotEngine)
    engine._BotEngine__config = Mock(strategy=name)
    engine._BotEngine__state_machine = Mock()
    engine._BotEngine__event_bus = Mock()
    engine._BotEngine__db = Mock()
    with patch.object(expected, "__init__", return_value=None) as constructor:
        instance = engine._BotEngine__strategy_factory()
    assert isinstance(instance, expected)
    constructor.assert_called_once()


def test_factory_rejects_unknown_strategy():
    engine = object.__new__(BotEngine)
    engine._BotEngine__config = Mock(strategy="UNKNOWN")
    with pytest.raises(ValueError, match="Unknown strategy"):
        engine._BotEngine__strategy_factory()
