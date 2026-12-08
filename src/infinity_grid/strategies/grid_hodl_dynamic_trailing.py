"""GridHODL native Kraken trailing with durable per-buy sell lifecycle.

Native orders remain disabled until explicit live approval and integration tests.
"""
from decimal import Decimal
from logging import getLogger

from infinity_grid.core.state_machine import States
from infinity_grid.infrastructure.dynamic_trailing import DynamicTrailingRepository
from infinity_grid.models.exchange import OrderInfoSchema
from infinity_grid.strategies.dynamic_trailing_service import DynamicTrailingService
from infinity_grid.strategies.dynamic_trailing_native import DynamicTrailingNativeGateway
from infinity_grid.strategies.trailing_followup import FollowupBuyHandoff
from infinity_grid.strategies.grid_hodl import GridHODLStrategy
from infinity_grid.strategies.trailing_execution import SellPhase

LOG = getLogger(__name__)


class GridHODLDynamicTrailingStrategy(GridHODLStrategy):
    def __init__(self, config, event_bus, state_machine, db):
        super().__init__(config, event_bus, state_machine, db)
        self._trailing_repository = DynamicTrailingRepository(db, config.userref)
        self._trailing_service = DynamicTrailingService(self._trailing_repository)
        self._followup_buys = FollowupBuyHandoff(db, config.userref)
        self._trailing_market = None

    def _new_sell_order(self, order_price, txid_to_delete=None):
        if self._config.dry_run:
            return
        if txid_to_delete is None:
            LOG.warning("Ignoring unassociated GridHODL trailing sell request")
            return
        order = self._rest_api.get_order_with_retry(txid=txid_to_delete)
        volume = Decimal(str(order.vol_exec))
        if order.status != self._exchange_domain.CLOSED or not volume.is_finite() or volume <= 0:
            LOG.warning("Buy %s not fully confirmed; awaiting reconciliation", txid_to_delete)
            return
        if (order.side != self._exchange_domain.BUY
                or order.pair != self._rest_api.rest_altname
                or order.userref != self._config.userref):
            raise ValueError("Buy does not belong to this bot and pair")
        entry_price = Decimal(str(order.price))
        if not entry_price.is_finite() or entry_price <= 0:
            raise ValueError("Invalid confirmed buy price")
        self._trailing_service.register_filled_buy(
            buy_txid=txid_to_delete, entry_price=entry_price, executed_volume=volume,
            target_percent=Decimal(str(self._config.profit_target_percent)),
            trail_percent=Decimal(str(self._config.trailing_distance_percent)),
        )
        self._orderbook_table.remove(filters={"txid": txid_to_delete})

    def _submit_triggered_sells(self):
        if self._config.dry_run:
            return
        if self._trailing_market is None:
            self._trailing_market = DynamicTrailingNativeGateway(
                self._trailing_service, self._rest_api, self._config.userref,
                allow_live_orders=False,
            )
        for position, _ in self._trailing_repository.list_positions():
            if position.sell.phase is SellPhase.TRIGGERED:
                if not self._trailing_market.allow_live_orders:
                    LOG.warning("Native trailing %s armed; live orders locked", position.trailing.buy_txid)
                    continue
                self._trailing_market.submit_armed_sell(position.trailing.buy_txid)

    def _register_completed_followups(self):
        for position, _ in self._trailing_repository.list_positions():
            sell = position.sell
            if sell.phase is SellPhase.FILLED and sell.exchange_txid:
                self._followup_buys.register(sell.exchange_txid, sell.buy_txid)

    def _process_followup_buys(self):
        """Reuse original GridHODL buy method with durable pre-submit claim."""
        self._register_completed_followups()
        if self._config.dry_run or self._trailing_market is None or not self._trailing_market.allow_live_orders:
            return
        for handoff in self._followup_buys.list_ready():
            sell_txid = handoff["sell_txid"]
            sell_order = self._rest_api.get_order_with_retry(txid=sell_txid)
            if (sell_order.status != self._exchange_domain.CLOSED
                    or sell_order.side != self._exchange_domain.SELL
                    or sell_order.pair != self._rest_api.rest_altname
                    or sell_order.userref != self._config.userref):
                raise ValueError("Follow-up sell is not a confirmed bot sale")
            position_record = self._trailing_repository.get(handoff["buy_txid"])
            if position_record is None or position_record[0].sell.phase is not SellPhase.FILLED:
                raise ValueError("Follow-up position is not fully filled")
            if (self._orderbook_table.count(filters={"side": self._exchange_domain.BUY})
                    >= self._config.n_open_buy_orders or self._max_investment_reached):
                continue
            if self._rest_api.get_pair_balance().quote_available <= self._amount_per_grid_plus_fee:
                continue
            price = self._get_buy_order_price(last_price=float(sell_order.price))
            if not self._followup_buys.claim(sell_txid):
                continue
            before = {order["txid"] for order in self._orderbook_table.get_orders(
                filters={"side": self._exchange_domain.BUY})}
            self.new_buy_order(order_price=price)
            after = {order["txid"] for order in self._orderbook_table.get_orders(
                filters={"side": self._exchange_domain.BUY})}
            created = after - before
            if len(created) == 1:
                self._followup_buys.complete(sell_txid, created.pop())
            else:
                LOG.error("Follow-up %s uncertain; Kraken reconciliation required", sell_txid)

    def _reconcile_confirmed_sells(self, received_order: OrderInfoSchema | None = None):
        for position, _ in self._trailing_repository.list_positions():
            intent = position.sell
            if intent.phase not in (SellPhase.OPEN, SellPhase.PARTIALLY_FILLED):
                continue
            if not intent.exchange_txid:
                raise ValueError("Confirmed sell missing Kraken transaction ID")
            if received_order is not None and received_order.txid != intent.exchange_txid:
                continue
            order = received_order or self._rest_api.get_order_with_retry(txid=intent.exchange_txid)
            if order is None:
                continue
            if (order.txid != intent.exchange_txid
                    or order.side != self._exchange_domain.SELL
                    or order.pair != self._rest_api.rest_altname
                    or order.userref != self._config.userref):
                raise ValueError("Trailing sell does not belong to this bot and pair")
            volume = Decimal(str(order.vol_exec))
            if not volume.is_finite() or volume < intent.executed_volume or volume > intent.requested_volume:
                raise ValueError("Invalid cumulative trailing sell volume")
            if order.status == self._exchange_domain.CLOSED:
                if volume != intent.requested_volume:
                    raise ValueError("Closed trailing sell has unfilled remainder; manual reconciliation required")
                if self._trailing_service.reconcile_fill(intent.buy_txid, volume):
                    self._followup_buys.register(intent.exchange_txid, intent.buy_txid)
            elif order.status in (self._exchange_domain.CANCELED, self._exchange_domain.EXPIRED):
                if volume == intent.requested_volume:
                    raise ValueError("Terminal sell reports full fill; manual reconciliation required")
                phase = SellPhase.CANCELED if order.status == self._exchange_domain.CANCELED else SellPhase.EXPIRED
                self._trailing_service.reconcile_terminal(intent.buy_txid, phase, volume)
                LOG.error("Trailing sell %s ended %s with volume %s; remainder blocked",
                          intent.exchange_txid, phase.value, volume)
            elif volume < intent.requested_volume:
                self._trailing_service.reconcile_fill(intent.buy_txid, volume)

    def _is_native_sell_txid(self, txid):
        return any(
            position.sell.exchange_txid == txid
            for position, _ in self._trailing_repository.list_positions()
        )

    def _route_order_outside_grid(self, order: OrderInfoSchema) -> bool:
        """Never interpret native executions as ordinary grid sell orders."""
        if (order.side != self._exchange_domain.SELL
                or order.pair != self._rest_api.rest_altname
                or order.userref != self._config.userref):
            return False
        if not self._is_native_sell_txid(order.txid):
            raise ValueError("Untracked sell order requires manual reconciliation")
        self._reconcile_confirmed_sells(order)
        self._orderbook_table.remove(filters={"txid": order.txid})
        self._pending_txids_table.remove(order.txid)
        return True

    def handle_filled_order_event(self, txid):
        order = self._rest_api.get_order_with_retry(txid=txid)
        if order is not None and self._route_order_outside_grid(order):
            self._process_followup_buys()
            return
        super().handle_filled_order_event(txid)

    def on_message(self, message):
        super().on_message(message)
        if not self._ready_to_trade or self._state_machine.state != States.RUNNING:
            return
        if message.channel == "executions":
            self._reconcile_confirmed_sells()
            self._process_followup_buys()
            return
        if message.channel != "ticker" or message.ticker_data.symbol != self._rest_api.ws_symbol:
            return
        price = Decimal(str(message.ticker_data.last))
        if not price.is_finite() or price <= 0:
            LOG.warning("Ignoring invalid trailing ticker price")
            return
        for position, _ in self._trailing_repository.list_positions():
            if position.sell.phase is SellPhase.WATCHING:
                self._trailing_service.arm_native_sell(position.trailing.buy_txid, price)
        self._reconcile_confirmed_sells()
        self._submit_triggered_sells()
        self._process_followup_buys()
