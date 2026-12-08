from infinity_grid.adapters.exchanges.kraken import KrakenExchangeRESTServiceAdapter


def test_kraken_native_stop_uses_executed_price_not_relative_description():
    parse = KrakenExchangeRESTServiceAdapter._parse_order
    order = {
        "descr": {"ordertype": "trailing-stop", "pair": "XBTEUR", "price": "+0.5%", "type": "sell"},
        "price": "0", "status": "open", "userref": 42, "vol": "0.01", "vol_exec": "0",
    }
    assert parse("sell-1", order).price == 0
    order.update(price="53720", status="closed", vol_exec="0.01")
    assert parse("sell-1", order).price == 53720
    order["descr"].update(ordertype="limit", price="51000")
    assert parse("sell-1", order).price == 51000
