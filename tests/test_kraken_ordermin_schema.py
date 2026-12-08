"""The existing Kraken AssetPairs adapter must expose ordermin without a new API."""
from decimal import Decimal

from infinity_grid.models.exchange import AssetPairInfoSchema


PAIR = dict(base="XXBT", quote="ZEUR", aclass_base="currency",
            aclass_quote="currency", lot_decimals=8, cost_decimals=5)


def test_kraken_ordermin_is_preserved_by_shared_asset_pair_schema():
    pair = AssetPairInfoSchema(**PAIR, ordermin="0.0001")
    assert Decimal(pair.ordermin) == Decimal("0.0001")
    assert pair.lot_decimals == 8


def test_non_kraken_pair_without_ordermin_remains_compatible():
    pair = AssetPairInfoSchema(**PAIR)
    assert pair.ordermin is None
