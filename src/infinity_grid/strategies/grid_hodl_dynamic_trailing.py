"""GridHODL native Kraken trailing with durable per-buy sell lifecycle.

Native orders are submitted only when the explicit live gate is open
(see ``trailing_live_gate``); dry-run and every unmarked process stay locked.
"""
from decimal import ROUND_UP, Decimal
from logging import getLogger
from time import monotonic

from infinity_grid.core.state_machine import States
from infinity_grid.exceptions import BotStateError
from infinity_grid.infrastructure.dynamic_trailing import DynamicTrailingRepository
from infinity_grid.models.exchange import OrderInfoSchema
from infinity_grid.strategies.dynamic_trailing_service import DynamicTrailingService
from infinity_grid.strategies.dynamic_trailing_native import (
    DynamicTrailingNativeGateway,
    InsufficientNativeSellBalance,
)
from infinity_grid.strategies.trailing_followup import FollowupBuyHandoff
from infinity_grid.strategies.grid_hodl import GridHODLStrategy
from infinity_grid.strategies.trailing_execution import SellPhase
from infinity_grid.strategies.trailing_live_gate import live_orders_enabled
from infinity_grid.strategies.trailing_order_reference import trailing_client_order_id
from infinity_grid.strategies.trailing_status import build_status_message, status_interval_seconds

LOG = getLogger(__name__)

# A sell that cannot be sent yet (not enough free coins) is retried at this pace
# instead of crashing the bot; the warning in Telegram is repeated at most hourly.
SELL_RETRY_SECONDS = 60.0
SELL_WARN_SECONDS = 3600.0


class GridHODLDynamicTrailingStrategy(GridHODLStrategy):
    def __init__(self, config, event_bus, state_machine, db):
        super().__init__(config, event_bus, state_machine, db)
        self._trailing_repository = DynamicTrailingRepository(db, config.userref)
        self._trailing_service = DynamicTrailingService(self._trailing_repository)
        self._followup_buys = FollowupBuyHandoff(db, config.userref)
        self._trailing_market = None
        self._next_recovery_check = 0.0
        self._status_interval = status_interval_seconds()
        self._next_status_at = None
        self._sell_retry_at = {}
        self._sell_warned_at = {}

    def _new_sell_order(self, order_price, txid_to_delete=None):
        if self._config.dry_run:
            return
        if txid_to_delete is None:
            LOG.warning("Ignoring unassociated GridHODL trailing sell request")
            return
        order = self._rest_api.get_order_with_retry(txid=txid_to_delete)
        volume = Decimal(str(order.vol_exec))
        if (order.status != self._exchange_domain.CLOSED or not volume.is_finite()
                or volume <= 0 or volume != Decimal(str(getattr(order, "vol", volume)))):
            LOG.warning("Buy %s not fully confirmed; awaiting reconciliation", txid_to_delete)
            return
        if (order.side != self._exchange_domain.BUY
                or not self._belongs_to_grid(order)):
            raise ValueError("Buy does not belong to this bot and pair")
        entry_price = Decimal(str(order.price))
        if not entry_price.is_finite() or entry_price <= 0:
            raise ValueError("Invalid confirmed buy price")
        created = self._trailing_service.register_filled_buy(
            buy_txid=txid_to_delete, entry_price=entry_price, executed_volume=volume,
            target_percent=Decimal(str(self._config.profit_target_percent)),
            trail_percent=Decimal(str(self._config.trailing_distance_percent)),
        )
        self._orderbook_table.remove(filters={"txid": txid_to_delete})
        if created:
            self._notify_buy_confirmed(entry_price, volume)

    # ------------------------------------------------------------------
    # Telegram messages for the trailing lifecycle. They are sent after the
    # state was stored and a failure here never affects trading.
    def _notify(self, build):
        try:
            self._event_bus.publish("notification", data={"message": build()})
        except Exception:
            LOG.exception("Notification failed; trading is not affected")

    def _label(self):
        return f"{self._config.name} ({self._config.base_currency}/{self._config.quote_currency})"

    def _notify_buy_confirmed(self, entry_price, volume):
        def build():
            target_percent = Decimal(str(self._config.profit_target_percent))
            target = entry_price * (Decimal(1) + target_percent / Decimal(100))
            return (
                f"✅ Kauf bestätigt: {self._label()}"
                f"\n├ Preis » {entry_price:.2f} {self._config.quote_currency}"
                f"\n├ Menge » {volume:f} {self._config.base_currency}"
                f"\n├ Trailing-Start » {target:.2f} {self._config.quote_currency}"
                f" (+{target_percent} %)"
                f"\n└ Trailing-Abstand » {self._config.trailing_distance_percent} %"
            )
        self._notify(build)

    def _notify_trailing_started(self, position, txid):
        def build():
            ticker = getattr(self, "_ticker", None)
            return (
                f"📈 Trailing-Verkauf aktiv: {self._label()}"
                f"\n├ Kraken-Order » {txid}"
                f"\n├ Menge » {position.sell.requested_volume:f} {self._config.base_currency}"
                f"\n├ Einstieg » {position.trailing.entry_price:.2f} {self._config.quote_currency}"
                f"\n├ Abstand » +{position.trailing.trail_percent} %"
                f"\n└ Kurs » {ticker if ticker else 'n/a'} {self._config.quote_currency}"
            )
        self._notify(build)

    def _notify_sell_completed(self, position, order, volume):
        def build():
            price = Decimal(str(order.price))
            entry = position.trailing.entry_price
            lines = [
                f"💰 Trailing-Verkauf ausgeführt: {self._label()}",
                f"├ Menge » {volume:f} {self._config.base_currency}",
            ]
            if price > 0:
                lines.append(f"├ Verkaufspreis » {price:.2f} {self._config.quote_currency}")
                change = (price / entry - 1) * 100
                lines.append(f"├ Einstieg » {entry:.2f} {self._config.quote_currency}")
                lines.append(f"└ Ergebnis » {change:+.2f} % (brutto, ohne Gebühren)")
            else:
                lines.append(f"└ Einstieg » {entry:.2f} {self._config.quote_currency}")
            return "\n".join(lines)
        self._notify(build)

    def _notify_followup_buy(self, price):
        self._notify(lambda: (
            f"🛒 Folgekauf gesetzt: {self._label()}"
            f"\n├ Preis » {float(price):.2f} {self._config.quote_currency}"
            f"\n└ Betrag » {self._config.amount_per_grid} {self._config.quote_currency}"
        ))

    def _warn_if_unrecognized_buy(self, order):
        """Report a filled buy that the grid base class would silently ignore.

        Orders without a client order ID follow the plain userref rule. An ID
        that matches no claimed follow-up is not tracked and thus not sold.
        """
        try:
            if (order is None or order.side != self._exchange_domain.BUY
                    or order.pair != self._rest_api.rest_altname
                    or not self._observed_client_id(order)
                    or self._belongs_to_grid(order)):
                return
        except Exception:
            LOG.exception("Could not classify a filled buy order")
            return
        LOG.warning("Filled buy %s has an unknown client order ID and is not tracked", order.txid)
        self._notify(lambda: (
            f"⚠️ {self._label()}"
            f"\n├ Gefüllte Kauforder {order.txid} gehört zu keinem Folgekauf"
            f"\n└ Sie wird nicht verfolgt, bitte bei Kraken prüfen"
        ))

    def _timers(self, name):
        table = getattr(self, name, None)
        if table is None:
            table = {}
            setattr(self, name, table)
        return table

    def _client_id(self, side, txid):
        return trailing_client_order_id(side, self._config.userref, txid)

    @staticmethod
    def _observed_client_id(order):
        return (getattr(order, "client_order_id", None) or "").replace("-", "").lower()

    def _belongs_to_grid(self, order):
        if order.pair != self._rest_api.rest_altname:
            return False
        client_id = self._observed_client_id(order)
        if not client_id:
            return order.userref == self._config.userref
        if order.side != self._exchange_domain.BUY or order.ordertype != "limit":
            return False
        return any(
            client_id == self._client_id("buy", row["sell_txid"])
            and row["followup_txid"] in (None, order.txid)
            for row in self._followup_buys.list_claimed()
        )

    def _owns_native_sell(self, order, buy_txid):
        if order.side != self._exchange_domain.SELL or order.pair != self._rest_api.rest_altname:
            return False
        client_id = self._observed_client_id(order)
        if client_id:
            return (client_id == self._client_id("sell", buy_txid)
                    and order.ordertype == "trailing-stop")
        return order.userref == self._config.userref

    @property
    def _investment(self):
        """Keep the existing grid limit inclusive of persisted unsold holdings."""
        unsold_at_cost = sum(
            position.trailing.entry_price
            * (position.sell.requested_volume - position.sell.executed_volume)
            for position, _ in self._trailing_repository.list_positions()
        )
        return super()._investment + float(unsold_at_cost)

    def _live_orders_enabled(self):
        """True only for a non-dry-run config plus the Compose live marker."""
        return live_orders_enabled(getattr(self, "_config", None))

    def _ensure_trailing_market(self):
        """Create the native gateway lazily; it is unlocked only by the live gate."""
        if self._trailing_market is None and self._live_orders_enabled():
            self._trailing_market = DynamicTrailingNativeGateway(
                self._trailing_service, self._rest_api, self._config.userref,
                allow_live_orders=self._live_orders_enabled(),
            )
        return self._trailing_market

    def _grid_order_writes_allowed(self):
        market = self._ensure_trailing_market()
        return market is not None and market.allow_live_orders

    def _validate_live_order_size(self):
        """Refuse a live start whose grid buys would fall below Kraken's minimum.

        The native sell uses the executed buy volume, so a buy below ordermin
        could never be sold again. Fail closed before any order is placed.
        """
        pair = self._rest_api.get_asset_pair_info()
        if pair.ordermin is None or not self._ticker:
            raise BotStateError("Live start refused: Kraken ordermin or ticker price unavailable")
        ordermin = Decimal(str(pair.ordermin))
        buy_price = Decimal(str(self._ticker)) / (Decimal(1) + Decimal(str(self._config.interval)))
        amount = Decimal(str(self._config.amount_per_grid))
        volume = amount / buy_price
        required = ordermin * Decimal("1.05")
        if volume < required:
            needed = (required * buy_price).quantize(Decimal("0.01"), rounding=ROUND_UP)
            raise BotStateError(
                f"Live start refused: {amount} {self._config.quote_currency} per grid buys only "
                f"{volume:.8f} {self._config.base_currency}, below Kraken ordermin {ordermin} (+5% margin). "
                f"Set INFINITY_GRID_RUN_AMOUNT_PER_GRID to at least {needed}.",
            )
        LOG.warning(
            "LIVE native trailing enabled: real orders on %s/%s, %s per grid, target %s%%, trail %s%%",
            self._config.base_currency, self._config.quote_currency, amount,
            self._config.profit_target_percent, self._config.trailing_distance_percent,
        )

    def _exchange_open_grid_orders(self):
        orders = {o.txid: o for o in super()._exchange_open_grid_orders()}
        for row in self._followup_buys.list_claimed():
            txid = row["followup_txid"]
            if not txid or txid in orders:
                continue
            if not self._orderbook_table.count(filters={"txid": txid}):
                continue
            order = self._rest_api.get_order_with_retry(txid=txid)
            if order.status in (self._exchange_domain.OPEN, self._exchange_domain.PENDING):
                if not self._belongs_to_grid(order):
                    raise ValueError("Tracked follow-up buy does not belong to this grid")
                orders[txid] = order
        return list(orders.values())

    def _recover_before_grid_sync(self):
        if self._live_orders_enabled():
            self._validate_live_order_size()
        self._recover_uncertain_orders()
        self._reconcile_confirmed_sells()
        self._register_completed_followups()

    def _recover_uncertain_orders(self):
        for position, _ in self._trailing_repository.list_positions():
            sell = position.sell
            if sell.phase not in (SellPhase.SUBMITTING, SellPhase.UNKNOWN) or sell.exchange_txid:
                continue
            client_id = self._client_id("sell", sell.buy_txid)
            order = self._rest_api.find_order_by_client_id(client_id)
            if order is None:
                continue
            if (self._observed_client_id(order) != client_id
                    or not self._owns_native_sell(order, sell.buy_txid)
                    or Decimal(str(order.vol)) != sell.requested_volume):
                raise ValueError("Recovered sell does not match persistent intent")
            self._trailing_service.confirm_sell(sell.buy_txid, order.txid)
        for row in self._followup_buys.list_uncertain():
            client_id = self._client_id("buy", row["sell_txid"])
            order = self._rest_api.find_order_by_client_id(client_id)
            if order is None:
                continue
            if (self._observed_client_id(order) != client_id
                    or order.side != self._exchange_domain.BUY
                    or order.pair != self._rest_api.rest_altname
                    or order.ordertype != "limit"):
                raise ValueError("Recovered buy does not match persistent handoff")
            self._assign_order_by_txid(order.txid)
            if order.status == self._exchange_domain.CLOSED:
                self._new_sell_order(order.price, order.txid)
            self._followup_buys.complete(row["sell_txid"], order.txid)

    def _before_grid_maintenance(self):
        if not self._grid_order_writes_allowed():
            return False
        if self._followup_buys.list_uncertain():
            return False
        if any(position.sell.phase in (SellPhase.UNKNOWN, SellPhase.SUBMITTING)
               for position, _ in self._trailing_repository.list_positions()):
            return False
        self._process_followup_buys()
        return not self._followup_buys.list_uncertain()

    def _submit_triggered_sells(self):
        if self._config.dry_run:
            return
        if self._trailing_market is None:
            self._trailing_market = DynamicTrailingNativeGateway(
                self._trailing_service, self._rest_api, self._config.userref,
                allow_live_orders=self._live_orders_enabled(),
            )
        for position, _ in self._trailing_repository.list_positions():
            if position.sell.phase is not SellPhase.TRIGGERED:
                continue
            buy_txid = position.trailing.buy_txid
            if not self._trailing_market.allow_live_orders:
                LOG.warning("Native trailing %s armed; live orders locked", buy_txid)
                continue
            retry_at = self._timers("_sell_retry_at")
            if monotonic() < retry_at.get(buy_txid, 0.0):
                continue
            try:
                txid = self._trailing_market.submit_armed_sell(buy_txid)
            except InsufficientNativeSellBalance as exc:
                # Nothing was sent, so waiting and retrying is safe and keeps
                # the bot (and all other positions) running.
                self._defer_sell(position, exc)
                continue
            retry_at.pop(buy_txid, None)
            if txid:
                self._notify_trailing_started(position, txid)

    def _defer_sell(self, position, exc):
        buy_txid = position.trailing.buy_txid
        now = monotonic()
        self._timers("_sell_retry_at")[buy_txid] = now + SELL_RETRY_SECONDS
        LOG.warning(
            "Native trailing sell for %s deferred: free balance %s, needed %s; retry in %d s",
            buy_txid, getattr(exc, "available", None), getattr(exc, "needed", None),
            int(SELL_RETRY_SECONDS),
        )
        warned = self._timers("_sell_warned_at")
        if now - warned.get(buy_txid, float("-inf")) < SELL_WARN_SECONDS:
            return
        warned[buy_txid] = now
        self._notify(lambda: (
            f"⚠️ Trailing-Verkauf wartet: {self._label()}"
            f"\n├ Zu wenig freies {self._config.base_currency} für "
            f"{position.sell.requested_volume:f}"
            f"\n├ Verfügbar » {getattr(exc, 'available', None)}"
            f"\n└ Es wurde keine Order gesendet, neuer Versuch in {int(SELL_RETRY_SECONDS)} s"
        ))

    def _register_completed_followups(self):
        for position, _ in self._trailing_repository.list_positions():
            sell = position.sell
            if sell.phase is SellPhase.FILLED and sell.exchange_txid:
                self._followup_buys.register(sell.exchange_txid, sell.buy_txid)

    def _process_followup_buys(self):
        """Reuse original GridHODL buy method with durable pre-submit claim."""
        self._register_completed_followups()
        if self._config.dry_run or not self._grid_order_writes_allowed():
            return
        if self._followup_buys.list_uncertain():
            return
        for handoff in self._followup_buys.list_ready():
            sell_txid = handoff["sell_txid"]
            sell_order = self._rest_api.get_order_with_retry(txid=sell_txid)
            if (sell_order is None or sell_order.txid != sell_txid
                    or sell_order.status != self._exchange_domain.CLOSED
                    or not self._owns_native_sell(sell_order, handoff["buy_txid"])):
                raise ValueError("Follow-up sell is not a confirmed bot sale")
            position_record = self._trailing_repository.get(handoff["buy_txid"])
            if (position_record is None or position_record[0].sell.phase is not SellPhase.FILLED
                    or position_record[0].sell.exchange_txid != sell_txid
                    or Decimal(str(sell_order.vol_exec)) != position_record[0].sell.requested_volume):
                raise ValueError("Follow-up position is not fully filled")
            if (self._orderbook_table.count(filters={"side": self._exchange_domain.BUY})
                    >= self._config.n_open_buy_orders or self._max_investment_reached):
                continue
            if self._rest_api.get_pair_balance().quote_available <= self._amount_per_grid_plus_fee:
                continue
            price = self._get_buy_order_price(last_price=float(sell_order.price))
            acknowledged = None

            def submit(**kwargs):
                nonlocal acknowledged
                if not self._followup_buys.claim(sell_txid):
                    return None
                kwargs.update(userref=None, client_order_id=self._client_id("buy", sell_txid))
                acknowledged = self._rest_api.create_order(**kwargs)
                return acknowledged

            self.new_buy_order(order_price=price, submit=submit)
            if acknowledged is not None:
                self._followup_buys.complete(sell_txid, acknowledged.txid)
                self._notify_followup_buy(price)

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
                    or not self._owns_native_sell(order, intent.buy_txid)):
                raise ValueError("Trailing sell does not belong to this bot and pair")
            volume = Decimal(str(order.vol_exec))
            if not volume.is_finite() or volume < intent.executed_volume or volume > intent.requested_volume:
                raise ValueError("Invalid cumulative trailing sell volume")
            if order.status == self._exchange_domain.CLOSED:
                if volume != intent.requested_volume:
                    raise ValueError("Closed trailing sell has unfilled remainder; manual reconciliation required")
                if self._trailing_service.reconcile_fill(intent.buy_txid, volume):
                    if self._followup_buys.register(intent.exchange_txid, intent.buy_txid):
                        self._notify_sell_completed(position, order, volume)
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
        if order.side != self._exchange_domain.SELL or order.pair != self._rest_api.rest_altname:
            return False
        if not self._is_native_sell_txid(order.txid):
            if not self._observed_client_id(order) and order.userref == self._config.userref:
                raise ValueError("Untracked sell order requires manual reconciliation")
            return False
        self._reconcile_confirmed_sells(order)
        self._orderbook_table.remove(filters={"txid": order.txid})
        self._pending_txids_table.remove(order.txid)
        return True

    def _handle_native_sell_event(self, txid):
        if not self._is_native_sell_txid(txid):
            return False
        # REST may lag. Keep the durable position for the existing recovery pass.
        order = self._rest_api.get_orders_info(txid=txid)
        if order is not None:
            if order.txid != txid or not self._route_order_outside_grid(order):
                raise ValueError("Invalid native sell execution reference")
        return True

    def _assign_order_by_txid(self, txid):
        if not self._handle_native_sell_event(txid):
            super()._assign_order_by_txid(txid)

    def _handle_cancel_order(self, txid):
        if not self._handle_native_sell_event(txid):
            super()._handle_cancel_order(txid)

    def handle_filled_order_event(self, txid):
        if self._handle_native_sell_event(txid):
            self._process_followup_buys()
            return
        order = self._rest_api.get_order_with_retry(txid=txid)
        if order is not None and self._route_order_outside_grid(order):
            self._process_followup_buys()
            return
        self._warn_if_unrecognized_buy(order)
        super().handle_filled_order_event(txid)

    def _maybe_send_status(self):
        """Send a read-only status summary through the existing notification channel.

        The first message follows right after the bot is ready (confirms Telegram
        works), then one per interval. A failure here is logged and never affects
        trading.
        """
        interval = getattr(self, "_status_interval", 0)
        if not interval or not getattr(self, "_ready_to_trade", False):
            return
        now = monotonic()
        next_due = getattr(self, "_next_status_at", None)
        if next_due is not None and now < next_due:
            return
        self._next_status_at = now + interval
        try:
            positions = [position for position, _ in self._trailing_repository.list_positions()]
            text = build_status_message(
                name=self._config.name, live=not self._config.dry_run,
                ticker=getattr(self, "_ticker", None),
                base=self._config.base_currency, quote=self._config.quote_currency,
                positions=positions,
                open_buys=self._orderbook_table.count(filters={"side": self._exchange_domain.BUY}),
                investment=self._investment, max_investment=self._config.max_investment,
            )
            self._event_bus.publish("notification", data={"message": text})
        except Exception:
            LOG.exception("Status notification failed; trading is not affected")

    def on_message(self, message):
        super().on_message(message)
        self._maybe_send_status()
        if not self._ready_to_trade or self._state_machine.state != States.RUNNING:
            return
        try:
            now = monotonic()
            due = now >= getattr(self, "_next_recovery_check", now + 1)
            if due:
                self._next_recovery_check = now + 30
                self._recover_uncertain_orders()
                self._reconcile_confirmed_sells()
            if message.channel == "executions":
                if message.type == "update":
                    for txid in dict.fromkeys(
                        event.order_id for event in message.executions
                        if event.exec_type == "trade"
                    ):
                        self._handle_native_sell_event(txid)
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
            self._submit_triggered_sells()
            self._process_followup_buys()
        except Exception:
            LOG.exception("Native trailing processing failed; durable orders will be reconciled on restart")
            self._state_machine.transition_to(States.ERROR)
