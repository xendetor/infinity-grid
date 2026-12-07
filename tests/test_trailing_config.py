from decimal import Decimal
import pytest
from infinity_grid.strategies.trailing_config import DynamicTrailingConfig


def test_defaults():
    config = DynamicTrailingConfig()
    assert config.profit_target_percent == Decimal('4.0')
    assert config.trailing_distance_percent == Decimal('0.5')


@pytest.mark.parametrize('target,trail', [('0', '0.5'), ('4', '1'), ('10.5', '0.25')])
def test_valid_settings(target, trail):
    config = DynamicTrailingConfig.from_values(target, trail)
    assert config.profit_target_percent == Decimal(target)
    assert config.trailing_distance_percent == Decimal(trail)


@pytest.mark.parametrize('target,trail', [('-1', '0.5'), ('4', '0'), ('4', '100'), ('NaN', '0.5'), ('4', 'Infinity'), ('oops', '0.5')])
def test_invalid_settings(target, trail):
    with pytest.raises(ValueError):
        DynamicTrailingConfig.from_values(target, trail)
