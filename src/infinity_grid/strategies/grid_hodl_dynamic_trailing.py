"""GridHODL with durable per-buy trailing and fail-closed market lifecycle.

Live market orders remain locked pending integration tests and explicit approval.
"""
from decimal import Decimal
from logging import getLogger

from infinity_grid.infrastructure.dynamic_trailing import DynamicTrailingRepository
from infinity_grid.strategies.dynamic_trailing_service import DynamicTrailingService
from infinity_grid.strategies.dynamic_trailing_market import DynamicTrailingMarketGateway
from infinity_grid.strategies.grid_hodl import GridHODLStrategy
from infinity_grid.strategies.trailing_execution import SellPhase

LOG = getLogger(__name__)


class GridHODLDynamicTrailingStrategy(GridHODLStrategy):
    def __init__(self, config, event_bus, state_machine, db):
        super().__init__(config, event_bus, state_machine, db)
        self._trailing_repository = DynamicTrailingRepository(db, config.userref)
        self._trailing_service = DynamicTrailingService(self._trailing_repository)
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
            self._trailing_market = DynamicTrailingMarketGateway(
                self._trailing_service, self._rest_api, self._config.userref,
                allow_live_orders=False,
            )
        for position, _ in self._trailing_repository.list_positions():
            if position.sell.phase is SellPhase.TRIGGERED:
                if not self._trailing_market.allow_live_orders:
                    LOG.warning("Trailing sell %s triggered but live orders locked", position.trailing.buy_txid)
                    continue
                self._trailing_market.submit_triggered_sell(position.trailing.buy_txid)

    def _reconcile_confirmed_sells(self):
        """Persist cumulative fills and terminal states; never auto-resubmit."""
        for position, _ in self._trailing_repository.list_positions():
            intent = position.sell
            if intent.phase not in (SellPhase.OPEN, SellPhase.PARTIALLY_FILLED):
                continue
            if not intent.exchange_txid:
                raise ValueError("Confirmed sell missing Kraken transaction ID")
            order = self._rest_api.get_order_with_retry(txid=intent.exchange_txid)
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
                self._trailing_service.reconcile_fill(intent.buy_txid, volume)
            elif order.status in (self._exchange_domain.CANCELED, self._exchange_domain.EXPIRED):
                if volume == intent.requested_volume:
                    raise ValueError("Terminal Kraken sell reports full fill; manual reconciliation required")
                phase = (SellPhase.CANCELED if order.status == self._exchange_domain.CANCELED else SellPhase.EXPIRED)
                self._trailing_service.reconcile_terminal(intent.buy_txid, phase, volume)
                LOG.error("Trailing sell %s ended %s with executed volume %s; remaining volume blocked",
                          intent.exchange_txid, phase.value, volume)
            elif volume < intent.requested_volume:
                self._trailing_service.reconcile_fill(intent.buy_txid, volume)
            # No automatic follow-up buy until idempotent grid handoff is implemented.

    def handle_filled_order_event(self, txid):
        for position, _ in self._trailing_repository.list_positions():
            if position.sell.exchange_txid == txid:
                self._reconcile_confirmed_sells()
                return
        order = self._rest_api.get_order_with_retry(txid=txid)
        if (order is not None and order.side == self._exchange_domain.SELL
                and order.pair == self._rest_api.rest_altname
                and order.userref == self._config.userref):
            raise ValueError("Untracked sell fill requires manual reconciliation")
        super().handle_filled_order_event(txid)

    def on_message(self, message):
        super().on_message(message)
        if not self._ready_to_trade:
            return
        if message.channel == "executions":
            self._reconcile_confirmed_sells()
            return
        if message.channel != "ticker" or message.ticker_data.symbol != self._rest_api.ws_symbol:
            return
        price = Decimal(str(message.ticker_data.last))
        if not price.is_finite() or price <= 0:
            LOG.warning("Ignoring invalid trailing ticker price")
            return
        for position, _ in self._trailing_repository.list_positions():
            if position.sell.phase is SellPhase.WATCHING:
                self._trailing_service.observe(position.trailing.buy_txid, price)
        self._reconcile_confirmed_sells()
        self._submit_triggered_sells()
