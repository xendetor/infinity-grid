"""Durable per-position trailing state using the CoreBot SQLAlchemy connection.

No exchange orders are submitted here. Persist a sell intent before submitting
an order, and reconcile uncertain submissions against Kraken before retrying.
"""

from decimal import Decimal

from sqlalchemy import Column, Integer, MetaData, String, Table, select, update
from sqlalchemy.exc import IntegrityError

from infinity_grid.strategies.trailing_execution import SellIntent, SellPhase
from infinity_grid.strategies.trailing_state import TrailingState
from infinity_grid.strategies.trailing_coordinator import TrailingPosition


class DynamicTrailingRepository:
    """Position storage scoped to a bot userref, shared by SQLite and PostgreSQL."""

    def __init__(self, db, userref: int):
        self.engine = db.engine
        self.userref = userref
        self.table = Table(
            "dynamic_trailing_positions", MetaData(),
            Column("userref", Integer, primary_key=True),
            Column("buy_txid", String(128), primary_key=True),
            Column("entry_price", String(80), nullable=False),
            Column("target_percent", String(80), nullable=False),
            Column("trail_percent", String(80), nullable=False),
            Column("peak", String(80)),
            Column("armed", Integer, nullable=False),
            Column("sell_pending", Integer, nullable=False),
            Column("client_reference", String(128), nullable=False),
            Column("requested_volume", String(80), nullable=False),
            Column("sell_phase", String(32), nullable=False),
            Column("exchange_txid", String(128)),
            Column("executed_volume", String(80), nullable=False),
            Column("revision", Integer, nullable=False, default=0),
        )
        self.table.create(self.engine, checkfirst=True)

    def _values(self, position: TrailingPosition) -> dict:
        state, sell = position.trailing, position.sell
        return {
            "entry_price": str(state.entry_price),
            "target_percent": str(state.target_percent),
            "trail_percent": str(state.trail_percent),
            "peak": str(state.peak) if state.peak is not None else None,
            "armed": int(state.armed),
            "sell_pending": int(state.sell_pending),
            "client_reference": sell.client_reference,
            "requested_volume": str(sell.requested_volume),
            "sell_phase": sell.phase.value,
            "exchange_txid": sell.exchange_txid,
            "executed_volume": str(sell.executed_volume),
        }

    def create(self, position: TrailingPosition) -> bool:
        """Idempotently register a confirmed buy; never overwrite an existing state."""
        values = self._values(position)
        try:
            with self.engine.begin() as connection:
                connection.execute(self.table.insert().values(
                    userref=self.userref, buy_txid=position.trailing.buy_txid,
                    revision=0, **values,
                ))
        except IntegrityError:
            return False
        return True

    def get(self, buy_txid: str) -> tuple[TrailingPosition, int] | None:
        with self.engine.connect() as connection:
            row = connection.execute(select(self.table).where(
                self.table.c.userref == self.userref,
                self.table.c.buy_txid == buy_txid,
            )).mappings().first()
        if row is None:
            return None
        state = TrailingState(
            buy_txid=buy_txid, entry_price=Decimal(row["entry_price"]),
            target_percent=Decimal(row["target_percent"]),
            trail_percent=Decimal(row["trail_percent"]),
            peak=Decimal(row["peak"]) if row["peak"] is not None else None,
            armed=bool(row["armed"]), sell_pending=bool(row["sell_pending"]),
        )
        sell = SellIntent(
            buy_txid=buy_txid, client_reference=row["client_reference"],
            requested_volume=Decimal(row["requested_volume"]),
            phase=SellPhase(row["sell_phase"]),
            exchange_txid=row["exchange_txid"],
            executed_volume=Decimal(row["executed_volume"]),
        )
        return TrailingPosition(state, sell), row["revision"]

    def list_positions(self) -> list[tuple[TrailingPosition, int]]:
        with self.engine.connect() as connection:
            txids = connection.execute(select(self.table.c.buy_txid).where(
                self.table.c.userref == self.userref,
            )).scalars().all()
        return [result for txid in txids if (result := self.get(txid)) is not None]

    def save(self, position: TrailingPosition, expected_revision: int) -> bool:
        """Compare-and-swap both trailing state and sell intent atomically."""
        with self.engine.begin() as connection:
            result = connection.execute(update(self.table).where(
                self.table.c.userref == self.userref,
                self.table.c.buy_txid == position.trailing.buy_txid,
                self.table.c.revision == expected_revision,
            ).values(**self._values(position), revision=expected_revision + 1))
            return result.rowcount == 1
