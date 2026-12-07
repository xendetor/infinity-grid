"""GridHODL variant with durable per-buy trailing positions.

This class intentionally does not submit market orders until the exchange
submission and reconciliation path is implemented and tested. A triggered
sell remains persisted and cannot silently fall back to a limit sell.
"""

from decimal import Decimal
from logging import getLogger

from infinity_grid.infrastructure.dynamic_trailing import DynamicTrailingRepository
from infinity_grid.strategies.dynamic_trailing_service import DynamicTrailingService
from infinity_grid.strategies.grid_hodl import GridHODLStrategy
from infinity_grid.strategies.trailing_execution import SellPhase

LOG = getLogger(__name__)


class GridHODLDynamicTrailingStrategy(GridHODLStrategy):
    """Persist confirmed buys and observe each position independently."""

    def __init__(self, config, event_bus, state_machine, db):
        super().__init__(config, event_bus, state_machine, db)
        self._trailing_repository = DynamicTrailingRepository(db, config.userref)
        self._trailing_service = DynamicTrailingService(self._trailing_repository)

    def _new_sell_order(self, order_price, txid_to_delete=None):
        """Replace the inherited immediate limit sell with buy registration."""
        if txid_to_delete is None:
            # No unassociated sell orders are permitted for this strategy.
            LOG.warning("Ignoring unassociated GridHODL trailing sell request")
            return
        order = self._rest_api.get_order_with_retry(txid=txid_to_delete)
        if order.status != self._exchange_domain.CLOSED or order.vol_exec <= 0:
            LOG.warning("Buy %s not fully confirmed; awaiting reconciliation", txid_to_delete)
            return
        if order.side != self._exchange_domain.BUY or order.pair != self._rest_api.rest_altname or order.userref != self._config.userref:
            raise ValueError("Buy does not belong to this bot and pair")
        self._trailing_service.register_filled_buy(
            buy_txid=txid_to_delete,
            entry_price=Decimal(str(order.price)),
            executed_volume=Decimal(str(order.vol_exec)),
            target_percent=Decimal(str(self._config.profit_target_percent)),
            trail_percent=Decimal(str(self._config.trailing_distance_percent)),
        )
        self._orderbook_table.remove(filters={"txid": txid_to_delete})

    def on_message(self, message):
        """Reuse CoreBot event handling, then persist fresh ticker observations."""
        super().on_message(message)
        if message.channel != "ticker" or not self._ready_to_trade:
            return
        if message.ticker_data.symbol != self._rest_api.ws_symbol:
            return
        price = Decimal(str(message.ticker_data.last))
        if not price.is_finite() or price <= 0:
            LOG.warning("Ignoring invalid trailing ticker price")
            return
        for position, _ in self._trailing_repository.list_positions():
            if position.sell.phase is SellPhase.WATCHING:
                self._trailing_service.observe(position.trailing.buy_txid, price)
            # Triggered orders remain durable and intentionally unsubmitted.
