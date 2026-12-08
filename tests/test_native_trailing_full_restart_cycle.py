"""Restart the real strategy and DB twice; only the Kraken boundary is fake."""
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import Mock, create_autospec

import pytest
from kraken.spot import User

from infinity_grid.adapters.exchanges.kraken import KrakenExchangeRESTServiceAdapter
from infinity_grid.core.state_machine import StateMachine, States
from infinity_grid.models.exchange import OrderInfoSchema
from infinity_grid.services.database import DBConnect
from infinity_grid.strategies.dynamic_trailing_native import DynamicTrailingNativeGateway
from infinity_grid.strategies.grid_hodl_dynamic_trailing import GridHODLDynamicTrailingStrategy
from infinity_grid.strategies.trailing_execution import SellPhase


@pytest.mark.parametrize('lose_followup_ack', [True, False])
def test_full_restart_cycle(tmp_path, lose_followup_ack):
    cfg = SimpleNamespace(
        userref=42, dry_run=False, profit_target_percent=4.0,
        trailing_distance_percent=0.5, max_investment=1500, interval=0.02,
        amount_per_grid=20, n_open_buy_orders=3, base_currency='BTC', quote_currency='EUR',
    )
    orders = {
        'first-buy': OrderInfoSchema(txid='first-buy', pair='XBTEUR', side='buy',
                                     status='closed', userref=42, vol=0.01,
                                     vol_exec=0.01, price=50000, ordertype='limit'),
    }
    exchange = Mock(spec=KrakenExchangeRESTServiceAdapter)
    exchange.rest_altname = 'XBTEUR'
    exchange.rest_symbol = 'XBT/EUR'
    exchange.get_open_orders.return_value = []
    exchange.get_order_with_retry.side_effect = lambda *, txid, **_: orders[txid]
    exchange.find_order_by_client_id.side_effect = lambda ref: next(
        (order for order in orders.values() if order.client_order_id == ref), None,
    )
    exchange.get_asset_pair_info.return_value = SimpleNamespace(lot_decimals=8, ordermin='0.0001')
    exchange.get_pair_balance.return_value = SimpleNamespace(base_available=0.01, quote_available=1000)
    exchange.truncate.side_effect = lambda *, amount, amount_type: format(
        Decimal(str(amount)).quantize(Decimal('0.01' if amount_type == 'price' else '0.00000001')), 'f',
    )

    def accept_then_maybe_timeout(**params):
        side = params['side']
        txid = 'native-sell' if side == 'sell' else 'followup-buy'
        assert txid not in orders, 'duplicate order submission'
        assert params['userref'] is None
        if side == 'sell':
            assert params['price'] == '+0.5%'
        orders[txid] = OrderInfoSchema(
            txid=txid, pair='XBTEUR', side=side, status='open', userref=0,
            ordertype=params['ordertype'], client_order_id=params['client_order_id'],
            vol=params['volume'], vol_exec=0, price=0 if side == 'sell' else params['price'],
        )
        if side == 'sell' or lose_followup_ack:
            raise TimeoutError('exchange accepted order but acknowledgement was lost')
        return SimpleNamespace(txid=txid)

    exchange.create_order.side_effect = accept_then_maybe_timeout

    def start():
        db = DBConnect(SimpleNamespace(sqlite_file=str(tmp_path / 'cycle.sqlite')))
        bot = GridHODLDynamicTrailingStrategy(cfg, Mock(), StateMachine(States.RUNNING), db)
        bot._rest_api = exchange
        bot._exchange_domain = KrakenExchangeRESTServiceAdapter.get_exchange_domain(exchange)
        bot._ticker = 54000.0
        bot._cost_decimals = 2
        bot._amount_per_grid_plus_fee = 20.1
        # Only the mocked exchange can be reached through this test gateway.
        bot._trailing_market = DynamicTrailingNativeGateway(
            bot._trailing_service, exchange, cfg.userref, allow_live_orders=True,
        )
        return db, bot

    db, bot = start()
    bot._orderbook_table.add(orders['first-buy'])
    bot.handle_filled_order_event('first-buy')
    assert bot._trailing_repository.get('first-buy')[0].sell.phase is SellPhase.WATCHING
    assert not bot._trailing_service.arm_native_sell('first-buy', Decimal('51999.99'))
    assert bot._trailing_service.arm_native_sell('first-buy', Decimal('52000'))
    with pytest.raises(TimeoutError):
        bot._submit_triggered_sells()
    assert bot._trailing_repository.get('first-buy')[0].sell.phase is SellPhase.UNKNOWN
    db.close()

    orders['native-sell'] = orders['native-sell'].model_copy(update={'price': 53720, 'vol_exec': 0.004})
    db, bot = start()
    bot._recover_before_grid_sync()
    assert bot._trailing_repository.get('first-buy')[0].sell.phase is SellPhase.PARTIALLY_FILLED
    assert bot._orderbook_table.count(filters={'side': 'sell'}) == 0
    bot._process_followup_buys()
    assert exchange.create_order.call_count == 1
    orders['native-sell'] = orders['native-sell'].model_copy(update={'status': 'closed', 'vol_exec': 0.01})
    if lose_followup_ack:
        with pytest.raises(TimeoutError):
            bot.handle_filled_order_event('native-sell')
        assert bot._followup_buys.get('native-sell')['phase'] == 'uncertain'
    else:
        bot.handle_filled_order_event('native-sell')
        assert bot._followup_buys.get('native-sell')['phase'] == 'submitted'
    db.close()

    db, bot = start()
    bot._recover_before_grid_sync()
    bot._GridStrategyBase__sync_order_book()
    assert bot._followup_buys.get('native-sell')['followup_txid'] == 'followup-buy'
    assert bot._orderbook_table.count(filters={'txid': 'followup-buy'}) == 1
    bot._recover_before_grid_sync()
    bot.handle_filled_order_event('native-sell')
    assert exchange.create_order.call_count == 2
    buy = orders['followup-buy']
    orders['followup-buy'] = buy.model_copy(update={'status': 'closed', 'vol_exec': buy.vol})
    bot.handle_filled_order_event('followup-buy')
    assert bot._trailing_repository.get('followup-buy')[0].sell.phase is SellPhase.WATCHING
    assert bot._orderbook_table.count(filters={'txid': 'followup-buy'}) == 0
    assert exchange.create_order.call_count == 2
    db.close()


def test_sdk_lookup_checks_closed_and_open_orders_without_mutation():
    adapter = object.__new__(KrakenExchangeRESTServiceAdapter)
    sdk = create_autospec(User, instance=True)
    adapter._KrakenExchangeRESTServiceAdapter__user_service = sdk
    client_id = 'da8e4ad59b78481c93e589746b0cf91f'
    payload = {
        'cl_ord_id': client_id, 'status': 'closed', 'price': '53720',
        'vol': '0.01', 'vol_exec': '0.01',
        'descr': {'pair': 'XBTEUR', 'type': 'sell', 'ordertype': 'trailing-stop', 'price': '+0.5%'},
    }
    sdk.get_open_orders.return_value = {'open': {}}
    sdk.get_closed_orders.return_value = {'closed': {'native-sell': payload}, 'count': 1}
    assert adapter.find_order_by_client_id(client_id).txid == 'native-sell'
    sdk.get_open_orders.assert_called_once_with(extra_params={'cl_ord_id': client_id})
    sdk.get_closed_orders.assert_called_once_with(extra_params={'cl_ord_id': client_id})
    sdk.get_closed_orders.return_value = {'closed': {}, 'count': 0}
    assert adapter.find_order_by_client_id(client_id) is None
    sdk.get_closed_orders.return_value = {'closed': {'foreign': {**payload, 'cl_ord_id': 'foreign'}}}
    with pytest.raises(ValueError, match='unmatched'):
        adapter.find_order_by_client_id(client_id)
