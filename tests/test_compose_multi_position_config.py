"""The shipped Compose values match the scenario covered by the multi-position test."""
from pathlib import Path

COMPOSE = (Path(__file__).resolve().parents[1] / 'docker-compose.yaml').read_text()


def test_compose_uses_five_orders_of_ten_with_seventy_cap():
    assert 'INFINITY_GRID_RUN_AMOUNT_PER_GRID: 10\n' in COMPOSE
    assert 'INFINITY_GRID_RUN_N_OPEN_BUY_ORDERS: 5\n' in COMPOSE
    assert 'INFINITY_GRID_RUN_MAX_INVESTMENT: 70\n' in COMPOSE
    assert 'INFINITY_GRID_RUN_PROFIT_TARGET_PERCENT: "4.0"' in COMPOSE
    assert 'INFINITY_GRID_RUN_TRAILING_DISTANCE_PERCENT: "0.5"' in COMPOSE
    assert 'command: ["dry-run"]' in COMPOSE
