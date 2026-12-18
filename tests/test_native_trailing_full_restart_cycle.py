"""Restart the real strategy and DB twice; only the Kraken boundary is fake."""
import os
from decimal import Decimal
from secrets import randbelow
from types import SimpleNamespace
from unittest.mock import Mock, create_autospec

import pytest
from kraken.spot import User

from infinity_grid.adapters.exchanges.kraken import KrakenExchangeRESTServiceAdapter
from infinity_grid.core.state_machine import StateMachine, States
from infinity_grid.models.exchange import ExecutionsUpdateSchema, OnMessageSchema, OrderInfoSchema
from infinity_grid.services.database import DBConnect
from infinity_grid.strategies.dynamic_trailing_native import DynamicTrailingNativeGateway
from infinity_grid.strategies.grid_hodl_dynamic_trailing import GridHODLDynamicTrailingStrategy
from infinity_grid.strategies.trailing_execution import SellPhase


@pytest.fixture
def restart_db_config(tmp_path):
    if os.environ.get('TRAILING_RESTART_TEST_BACKEND') != 'postgresql':
        return SimpleNamespace(sqlite_file=str(tmp_path / 'cycle.sqlite')), 'sqlite'
    # The Compose CI job uses a dedicated disposable project and database volume.
    return SimpleNamespace(
        sqlite_file=None,
        db_host=os.environ['INFINITY_GRID_RUN_DB_HOST'],
        db_port=int(os.environ['INFINITY_GRID_RUN_DB_PORT']),
        db_name=os.environ['INFINITY_GRID_RUN_DB_NAME'],
        db_user=os.environ['INFINITY_GRID_RUN_DB_USER'],
        db_password=os.environ['INFINITY_GRID_RUN_DB_PASSWORD'],
    ), 'postgresql'


@pytest.mark.parametrize('lose_followup_ack', [True, False])
def test_full_restart_cycle(restart_db_config, lose_followup_ack, request):
    db_config, backend = restart_db_config
    userref = 1 + randbelow(2**30)
    buy_txid, sell_txid, followup_txid = (
        f'{label}-{userref}' for label in ('first-buy', 'native-sell', 'followup-buy')
    )
    cfg = SimpleNamespace(
        userref=userref, dry_run=False, profit_target_percent=4.0,
        trailing_distance_percent=0.5, max_investment=1500, interval=0.02,
        amount_per_grid=20, n_open_buy_orders=3, base_currency='BTC', quote_currency='EUR',
    )
    orders = {
        buy_txid: OrderInfoSchema(txid=buy_txid, pair='XBTEUR', side='buy',
                                  status='closed', userref=userref, vol=0.01,
                                  vol_exec=0.01, price=50000, ordertype='limit'),
    }
    exchange = Mock(spec=KrakenExchangeRESTServiceAdapter)
    exchange.rest_altname = 'XBTEUR'
    exchange.rest_symbol = 'XBT/EUR'
    exchange.get_open_orders.return_value = []
    exchange.get_orders_info.side_effect = lambda *, txid: orders.get(txid)
    exchange.get_order_with_retry.side_effect = lambda *, txid, **_: orders[txid]
    visible = set()
    exchange.find_order_by_client_id.side_effect = lambda ref: next(
        (order for txid, order in orders.items()
         if txid in visible and order.client_order_id == ref), None,
    )
    exchange.get_asset_pair_info.return_value = SimpleNamespace(lot_decimals=8, ordermin='0.0001')
    exchange.get_pair_balance.return_value = SimpleNamespace(base_available=0.01, quote_available=1000)
    exchange.truncate.side_effect = lambda *, amount, amount_type: format(
        Decimal(str(amount)).quantize(Decimal('0.01' if amount_type == 'price' else '0.00000001')), 'f',
    )

    def accept_then_maybe_timeout(**params):
        side = params['side']
        txid = sell_txid if side == 'sell' else followup_txid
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
        db = DBConnect(db_config)
        request.addfinalizer(db.close)
        assert db.engine.dialect.name == backend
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
    bot._orderbook_table.add(orders[buy_txid])
    bot.handle_filled_order_event(buy_txid)
    assert bot._trailing_repository.get(buy_txid)[0].sell.phase is SellPhase.WATCHING
    assert not bot._trailing_service.arm_native_sell(buy_txid, Decimal('51999.99'))
    assert bot._trailing_service.arm_native_sell(buy_txid, Decimal('52000'))
    with pytest.raises(TimeoutError):
        bot._submit_triggered_sells()
    assert bot._trailing_repository.get(buy_txid)[0].sell.phase is SellPhase.UNKNOWN
    db.close()

    orders[sell_txid] = orders[sell_txid].model_copy(update={'price': 53720, 'vol_exec': 0.004})
    db, bot = start()
    bot._recover_before_grid_sync()
    bot._submit_triggered_sells()
    bot._process_followup_buys()
    assert bot._trailing_repository.get(buy_txid)[0].sell.phase is SellPhase.UNKNOWN
    assert exchange.create_order.call_count == 1
    visible.add(sell_txid)
    bot._recover_before_grid_sync()
    assert bot._trailing_repository.get(buy_txid)[0].sell.phase is SellPhase.PARTIALLY_FILLED
    assert bot._orderbook_table.count(filters={'side': 'sell'}) == 0
    bot._process_followup_buys()
    assert exchange.create_order.call_count == 1
    bot._ready_to_trade = True
    bot._next_recovery_check = float('inf')

    def execution(kind):
        message = OnMessageSchema(channel='executions', type='update')
        message.executions = [ExecutionsUpdateSchema(order_id=sell_txid, exec_type=kind)]
        bot.on_message(message)
        assert bot._state_machine.state == States.RUNNING

    lookup = exchange.get_orders_info.side_effect
    exchange.get_orders_info.side_effect = lambda *, txid: None
    exchange.get_order_with_retry.reset_mock()
    for kind in ('new', 'filled', 'canceled', 'expired'):
        execution(kind)
    exchange.get_order_with_retry.assert_not_called()
    exchange.cancel_order.assert_not_called()
    exchange.get_orders_info.side_effect = lookup
    orders[sell_txid] = orders[sell_txid].model_copy(update={'vol_exec': 0.006})
    execution('trade')
    execution('trade')
    position = bot._trailing_repository.get(buy_txid)[0]
    assert position.sell.phase is SellPhase.PARTIALLY_FILLED
    assert position.sell.executed_volume == Decimal('0.006')
    assert exchange.create_order.call_count == 1
    orders[sell_txid] = orders[sell_txid].model_copy(update={'status': 'closed', 'vol_exec': 0.01})
    if lose_followup_ack:
        with pytest.raises(TimeoutError):
            bot.handle_filled_order_event(sell_txid)
        assert bot._followup_buys.get(sell_txid)['phase'] == 'uncertain'
    else:
        bot.handle_filled_order_event(sell_txid)
        assert bot._followup_buys.get(sell_txid)['phase'] == 'submitted'
    db.close()

    db, bot = start()
    if lose_followup_ack:
        bot._recover_before_grid_sync()
        bot._process_followup_buys()
        assert bot._followup_buys.get(sell_txid)['phase'] == 'uncertain'
        assert bot._orderbook_table.count(filters={'txid': followup_txid}) == 0
        assert exchange.create_order.call_count == 2
    visible.add(followup_txid)
    bot._recover_before_grid_sync()
    bot._GridStrategyBase__sync_order_book()
    assert bot._followup_buys.get(sell_txid)['followup_txid'] == followup_txid
    assert bot._orderbook_table.count(filters={'txid': followup_txid}) == 1
    bot._recover_before_grid_sync()
    bot.handle_filled_order_event(sell_txid)
    assert exchange.create_order.call_count == 2
    buy = orders[followup_txid]
    orders[followup_txid] = buy.model_copy(update={'status': 'closed', 'vol_exec': buy.vol})
    bot.handle_filled_order_event(followup_txid)
    assert bot._trailing_repository.get(followup_txid)[0].sell.phase is SellPhase.WATCHING
    assert bot._orderbook_table.count(filters={'txid': followup_txid}) == 0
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
