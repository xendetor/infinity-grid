"""Five grid buys, several independent trailing positions, 70 EUR cap.

The real strategy and the real database are used; only the Kraken boundary is
fake. Runs on SQLite by default and on PostgreSQL in the Compose CI job
(TRAILING_RESTART_TEST_BACKEND=postgresql).
"""
import os
from decimal import Decimal
from itertools import count
from secrets import randbelow
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from infinity_grid.adapters.exchanges.kraken import KrakenExchangeRESTServiceAdapter
from infinity_grid.core.state_machine import StateMachine, States
from infinity_grid.models.exchange import ExecutionsUpdateSchema, OnMessageSchema, OrderInfoSchema
from infinity_grid.services.database import DBConnect
from infinity_grid.strategies.dynamic_trailing_native import DynamicTrailingNativeGateway
from infinity_grid.strategies.grid_hodl_dynamic_trailing import GridHODLDynamicTrailingStrategy
from infinity_grid.strategies.trailing_execution import SellPhase
from infinity_grid.strategies.trailing_live_gate import LIVE_ORDERS_ENV

MAX_INVESTMENT = 70
AMOUNT_PER_GRID = 10
N_OPEN_BUY_ORDERS = 5
FEE_FACTOR = 1.0025
TICKER = 41600.0


@pytest.fixture
def restart_db_config(tmp_path):
    if os.environ.get('TRAILING_RESTART_TEST_BACKEND') != 'postgresql':
        return SimpleNamespace(sqlite_file=str(tmp_path / 'multi.sqlite')), 'sqlite'
    return SimpleNamespace(
        sqlite_file=None,
        db_host=os.environ['INFINITY_GRID_RUN_DB_HOST'],
        db_port=int(os.environ['INFINITY_GRID_RUN_DB_PORT']),
        db_name=os.environ['INFINITY_GRID_RUN_DB_NAME'],
        db_user=os.environ['INFINITY_GRID_RUN_DB_USER'],
        db_password=os.environ['INFINITY_GRID_RUN_DB_PASSWORD'],
    ), 'postgresql'


class Harness:
    """Real strategy + database; Kraken is a small in-memory exchange."""

    def __init__(self, db_config, backend, request):
        self.db_config, self.backend, self.request = db_config, backend, request
        self.userref = 1 + randbelow(2**30)
        self.cfg = SimpleNamespace(
            userref=self.userref, dry_run=False, profit_target_percent=4.0,
            trailing_distance_percent=0.5, max_investment=MAX_INVESTMENT, interval=0.02,
            amount_per_grid=AMOUNT_PER_GRID, n_open_buy_orders=N_OPEN_BUY_ORDERS,
            base_currency='BTC', quote_currency='EUR', name='Dynamic Trailing BTC/EUR',
        )
        self.orders = {}
        self.created = []
        self.visible = set()
        self.ids = count(1)
        self.lose_next_sell_ack = False
        self.peak = 0.0
        self.ticker = TICKER
        self.db = self.bot = None

        ex = Mock(spec=KrakenExchangeRESTServiceAdapter)
        ex.rest_altname = 'XBTEUR'
        ex.rest_symbol = 'XBT/EUR'
        ex.get_open_orders.side_effect = lambda **_: [
            o for o in self.orders.values()
            if o.status == 'open' and o.side == 'buy' and o.userref == self.userref
        ]
        ex.get_orders_info.side_effect = lambda *, txid: self.orders.get(txid)
        ex.get_order_with_retry.side_effect = lambda *, txid, **_: self.orders[txid]
        ex.cancel_order.side_effect = lambda *, txid, **_: self.update(txid, status='canceled')
        ex.find_order_by_client_id.side_effect = lambda ref: next(
            (o for txid, o in self.orders.items()
             if txid in self.visible and o.client_order_id == ref), None,
        )
        ex.get_asset_pair_info.return_value = SimpleNamespace(lot_decimals=8, ordermin='0.00005')
        ex.get_pair_balance.return_value = SimpleNamespace(base_available=1, quote_available=1000)
        ex.truncate.side_effect = lambda *, amount, amount_type: format(
            Decimal(str(amount)).quantize(Decimal('0.01' if amount_type == 'price' else '0.00000001')), 'f',
        )
        ex.create_order.side_effect = self._create_order
        self.exchange = ex

    # ---- fake Kraken -----------------------------------------------------
    def _create_order(self, **p):
        side = p['side']
        txid = f'{side}-{next(self.ids)}-{self.userref}'
        self.created.append({**p, 'txid': txid})
        userref = p.get('userref')
        fields = dict(
            txid=txid, pair='XBTEUR', side=side, status='open',
            userref=0 if userref is None else userref, ordertype=p['ordertype'],
            vol=p['volume'], vol_exec=0, price=0 if side == 'sell' else p['price'],
        )
        if p.get('client_order_id'):
            fields['client_order_id'] = p['client_order_id']
        self.orders[txid] = OrderInfoSchema(**fields)
        if side == 'sell' and self.lose_next_sell_ack:
            self.lose_next_sell_ack = False
            raise TimeoutError('exchange accepted order but acknowledgement was lost')
        return SimpleNamespace(txid=txid)

    def update(self, txid, **changes):
        self.orders[txid] = self.orders[txid].model_copy(update=changes)

    def created_buys(self):
        return [c for c in self.created if c['side'] == 'buy']

    def created_sells(self):
        return [c for c in self.created if c['side'] == 'sell']

    def open_buys_at_exchange(self):
        return [o for o in self.orders.values() if o.side == 'buy' and o.status == 'open']

    # ---- bot lifecycle -----------------------------------------------------
    def start(self):
        db = DBConnect(self.db_config)
        self.request.addfinalizer(db.close)
        assert db.engine.dialect.name == self.backend
        bot = GridHODLDynamicTrailingStrategy(self.cfg, Mock(), StateMachine(States.RUNNING), db)
        bot._rest_api = self.exchange
        bot._exchange_domain = KrakenExchangeRESTServiceAdapter.get_exchange_domain(self.exchange)
        bot._ticker = self.ticker
        bot._cost_decimals = 2
        bot._amount_per_grid_plus_fee = AMOUNT_PER_GRID * FEE_FACTOR
        # Only the fake exchange can be reached through this test gateway.
        bot._trailing_market = DynamicTrailingNativeGateway(
            bot._trailing_service, self.exchange, self.userref, allow_live_orders=True,
        )
        bot._ready_to_trade = True
        bot._next_recovery_check = float('inf')
        self.db, self.bot = db, bot
        return bot

    def restart(self):
        self.db.close()
        return self.start()

    def set_ticker(self, price):
        self.ticker = float(price)
        self.bot._ticker = self.ticker

    def tick(self):
        """What every ticker update does: grid maintenance."""
        self.bot._GridStrategyBase__check_price_range()
        self.record()

    def startup(self):
        """Startup recovery and orderbook sync, as in __prepare_for_trading."""
        self.bot._recover_before_grid_sync()
        self.bot._GridStrategyBase__sync_order_book()
        self.record()

    def fill_buy(self, txid, move_ticker=True):
        order = self.orders[txid]
        self.update(txid, status='closed', vol_exec=order.vol)
        if move_ticker:  # the market fell to our limit price
            self.set_ticker(order.price)
        self.bot.handle_filled_order_event(txid)
        self.record()

    def execution(self, txid, kind):
        message = OnMessageSchema(channel='executions', type='update')
        message.executions = [ExecutionsUpdateSchema(order_id=txid, exec_type=kind)]
        self.bot.on_message(message)
        assert self.bot._state_machine.state == States.RUNNING
        self.record()

    # ---- inspection --------------------------------------------------------
    def phase(self, buy_txid):
        return self.bot._trailing_repository.get(buy_txid)[0].sell.phase

    def position(self, buy_txid):
        return self.bot._trailing_repository.get(buy_txid)[0]

    def exposure(self):
        """Open buy orders at Kraken plus unsold positions at cost."""
        open_buys = sum(o.price * o.vol for o in self.open_buys_at_exchange())
        held = sum(
            p.trailing.entry_price * (p.sell.requested_volume - p.sell.executed_volume)
            for p, _ in self.bot._trailing_repository.list_positions()
        )
        return open_buys + float(held)

    def record(self):
        exposure = self.exposure()
        self.peak = max(self.peak, exposure)
        assert exposure <= MAX_INVESTMENT, f'exposure {exposure} above {MAX_INVESTMENT}'

    def open_buy_count(self):
        return self.bot._orderbook_table.count(filters={'side': 'buy'})

    def entry(self, buy_txid):
        return Decimal(str(self.orders[buy_txid].price))


@pytest.fixture
def harness(restart_db_config, request, monkeypatch):
    monkeypatch.delenv(LIVE_ORDERS_ENV, raising=False)
    monkeypatch.setattr('infinity_grid.strategies.grid_base.sleep', lambda *_: None)
    db_config, backend = restart_db_config
    return Harness(db_config, backend, request)


def test_five_positions_respect_cap_and_trail_independently(harness):
    h = harness
    bot = h.start()

    # 1. Five staggered post-only grid buys of 10 EUR; no sell order exists yet.
    h.tick()
    buys = h.created_buys()
    assert len(buys) == 5
    prices = [c['price'] for c in buys]
    assert prices == sorted(prices, reverse=True)
    assert prices[0] == pytest.approx(TICKER / 1.02, abs=0.01)
    assert all(c['userref'] == h.userref and c['oflags'] == 'post' for c in buys)
    assert 49.9 < h.exposure() <= 50.01
    assert not h.created_sells()
    b = [c['txid'] for c in buys]

    # 2. Two buys fill (price fell to them): no sell order is placed, one
    #    replacement buy appears, then the investment guard stops further buys.
    h.fill_buy(b[0])
    h.tick()
    assert len(h.created_buys()) == 6
    h.fill_buy(b[1])
    h.tick()
    assert len(h.created_buys()) == 6
    assert bot._max_investment_reached
    assert not h.created_sells()
    assert h.open_buy_count() == 4
    assert h.phase(b[0]) is SellPhase.WATCHING and h.phase(b[1]) is SellPhase.WATCHING
    assert 59.5 < h.exposure() <= MAX_INVESTMENT

    # 3. Each position has its own +4 % activation. Only the lower entry arms.
    e1, e2 = h.entry(b[0]), h.entry(b[1])
    price = e2 * Decimal('1.0401')
    assert price < e1 * Decimal('1.04')
    assert not bot._trailing_service.arm_native_sell(b[0], price)
    assert bot._trailing_service.arm_native_sell(b[1], price)
    bot._submit_triggered_sells()
    bot._submit_triggered_sells()
    sells = h.created_sells()
    assert len(sells) == 1
    assert sells[0]['ordertype'] == 'trailing-stop' and sells[0]['price'] == '+0.5%'
    assert sells[0]['userref'] is None and sells[0]['client_order_id']
    assert Decimal(str(sells[0]['volume'])) == Decimal(str(h.orders[b[1]].vol_exec))
    assert h.phase(b[0]) is SellPhase.WATCHING
    assert h.phase(b[1]) is SellPhase.OPEN
    sell1 = sells[0]['txid']
    assert h.position(b[1]).sell.exchange_txid == sell1

    # 4. Restart: both positions and all open buys survive; nothing is re-sent.
    total_before = len(h.created)
    bot = h.restart()
    h.startup()
    h.tick()
    assert len(h.created) == total_before
    assert h.phase(b[0]) is SellPhase.WATCHING and h.phase(b[1]) is SellPhase.OPEN
    assert len(bot._trailing_repository.list_positions()) == 2
    assert h.open_buy_count() == 4

    # 5. Partial fill with duplicate events is counted once and sends nothing.
    partial = round(h.orders[sell1].vol * 0.4, 8)
    h.update(sell1, vol_exec=partial)
    h.execution(sell1, 'trade')
    h.execution(sell1, 'trade')
    assert h.phase(b[1]) is SellPhase.PARTIALLY_FILLED
    assert h.position(b[1]).sell.executed_volume == Decimal(str(partial))
    assert len(h.created) == total_before

    # 6. The market rose; full fill: exactly one follow-up buy, even with duplicate events.
    h.set_ticker(40700.0)
    h.update(sell1, status='closed', vol_exec=h.orders[sell1].vol, price=float(e2 * Decimal('1.045')))
    bot.handle_filled_order_event(sell1)
    h.record()
    assert h.phase(b[1]) is SellPhase.FILLED
    assert len(h.created_buys()) == 7
    followup = h.created_buys()[-1]
    assert followup['userref'] is None and followup['client_order_id']
    assert bot._followup_buys.get(sell1)['phase'] == 'submitted'
    bot.handle_filled_order_event(sell1)
    h.execution(sell1, 'filled')
    h.tick()
    assert len(h.created_buys()) == 7
    assert h.open_buy_count() == 5
    assert h.phase(b[0]) is SellPhase.WATCHING
    assert len(h.created_sells()) == 1

    # 7. Restart again: follow-up buy is known, nothing is duplicated.
    total_before = len(h.created)
    bot = h.restart()
    h.startup()
    bot._process_followup_buys()
    h.tick()
    assert len(h.created) == total_before
    assert h.phase(b[0]) is SellPhase.WATCHING and h.phase(b[1]) is SellPhase.FILLED
    assert h.open_buy_count() == 5

    # 8. Second position arms later and has its own native sell.
    assert bot._trailing_service.arm_native_sell(b[0], e1 * Decimal('1.0401'))
    bot._submit_triggered_sells()
    assert len(h.created_sells()) == 2
    sell2 = h.created_sells()[-1]
    assert sell2['client_order_id'] != sells[0]['client_order_id']
    assert h.phase(b[0]) is SellPhase.OPEN and h.phase(b[1]) is SellPhase.FILLED

    # 9. All five buy slots are full, so the second follow-up is deferred, not forced.
    h.update(sell2['txid'], status='closed', vol_exec=h.orders[sell2['txid']].vol,
             price=float(e1 * Decimal('1.045')))
    bot.handle_filled_order_event(sell2['txid'])
    h.record()
    assert h.phase(b[0]) is SellPhase.FILLED
    assert len(h.created_buys()) == 7
    assert len(bot._followup_buys.list_ready()) == 1
    assert h.open_buy_count() == 5

    # 10. A slot frees up because buy b[2] fills. The deferred follow-up would sit 0.2 % away from
    #     that fresh buy (the same order twice). It is not placed there: it moves down in whole grid
    #     steps until it keeps one step from every other buy, or it keeps waiting. Either way the
    #     slot is filled exactly once and no two open buys end up closer than the grid's own minimum.
    h.set_ticker(39900.0)
    h.fill_buy(b[2], move_ticker=False)
    h.tick()
    assert len(h.created_buys()) == 8
    assert len(bot._followup_buys.list_ready()) <= 1
    assert h.open_buy_count() == 5
    h.tick()
    assert len(h.created_buys()) == 8
    assert h.open_buy_count() == 5
    open_prices = sorted(o.price for o in h.open_buys_at_exchange())
    for lower, upper in zip(open_prices, open_prices[1:]):
        assert upper / lower >= 1.0099, (lower, upper)

    # Peak exposure stayed at the guard level, never above the 70 EUR cap.
    assert 59.5 < h.peak <= MAX_INVESTMENT


def test_rally_shifts_buys_up_without_breaking_cap(harness):
    h = harness
    bot = h.start()
    h.tick()
    b = [c['txid'] for c in h.created_buys()]
    assert len(b) == 5

    h.fill_buy(b[0])
    h.tick()
    h.fill_buy(b[1])
    h.tick()
    assert len(h.created_buys()) == 6 and h.open_buy_count() == 4
    old_open = {o.txid for o in h.open_buys_at_exchange()}

    # The price rallies far above the grid: open buys are cancelled and re-placed
    # higher, but the two held positions still count against the 70 EUR cap.
    h.set_ticker(TICKER)
    h.tick()
    assert h.exchange.cancel_order.call_count == 4
    assert all(h.orders[txid].status == 'canceled' for txid in old_open)
    assert len(h.created_buys()) == 10
    assert len(h.open_buys_at_exchange()) == 4 and h.open_buy_count() == 4
    assert not h.created_sells()
    assert h.phase(b[0]) is SellPhase.WATCHING and h.phase(b[1]) is SellPhase.WATCHING
    assert 59.5 < h.exposure() <= MAX_INVESTMENT
    assert bot._max_investment_reached


def test_lost_sell_acknowledgement_pauses_grid_until_reconciled(harness):
    h = harness
    bot = h.start()
    h.tick()
    b = [c['txid'] for c in h.created_buys()]
    assert len(b) == 5

    # One buy fills; a slot is free and the cap leaves plenty of headroom.
    h.fill_buy(b[0])
    assert bot._trailing_service.arm_native_sell(b[0], h.entry(b[0]) * Decimal('1.0401'))
    h.lose_next_sell_ack = True
    with pytest.raises(TimeoutError):
        bot._submit_triggered_sells()
    assert h.phase(b[0]) is SellPhase.UNKNOWN
    assert len(h.created_sells()) == 1
    sell_txid = h.created_sells()[0]['txid']

    # While the sell is uncertain the whole grid stays paused and nothing is re-sent.
    h.tick()
    bot._submit_triggered_sells()
    assert len(h.created_buys()) == 5 and len(h.created_sells()) == 1

    # Restart while Kraken still does not show the order: still paused.
    bot = h.restart()
    bot._recover_before_grid_sync()
    h.tick()
    assert h.phase(b[0]) is SellPhase.UNKNOWN
    assert len(h.created_buys()) == 5 and len(h.created_sells()) == 1

    # Kraken shows the order: it is adopted, not replaced, and the grid resumes.
    h.visible.add(sell_txid)
    bot._recover_before_grid_sync()
    assert h.phase(b[0]) is SellPhase.OPEN
    assert h.position(b[0]).sell.exchange_txid == sell_txid
    h.tick()
    assert len(h.created_sells()) == 1
    assert len(h.created_buys()) == 6
    assert h.peak <= MAX_INVESTMENT
