"""Durable handoff to the existing GridHODL buy-order implementation.

A claimed handoff is NEVER automatically retried after a crash or ambiguous
exchange response. Reconcile it against Kraken order history first.
"""
from sqlalchemy import Column, Integer, MetaData, String, Table, select, update
from sqlalchemy.exc import IntegrityError


class FollowupBuyHandoff:
    def __init__(self, db, userref: int):
        self.engine = db.engine
        self.userref = userref
        self.table = Table(
            "dynamic_trailing_followup_buys", MetaData(),
            Column("userref", Integer, primary_key=True),
            Column("sell_txid", String(128), primary_key=True),
            Column("buy_txid", String(128), nullable=False),
            Column("phase", String(32), nullable=False),
            Column("followup_txid", String(128)),
        )
        self.table.create(self.engine, checkfirst=True)

    def register(self, sell_txid: str, buy_txid: str) -> bool:
        """Idempotent handoff registration after a verified completed sell."""
        if not sell_txid or not buy_txid:
            raise ValueError("Transaction IDs are required")
        try:
            with self.engine.begin() as conn:
                conn.execute(self.table.insert().values(
                    userref=self.userref, sell_txid=sell_txid,
                    buy_txid=buy_txid, phase="ready"))
        except IntegrityError:
            return False
        return True

    def claim(self, sell_txid: str) -> bool:
        """Persist an exclusive claim BEFORE any call that might create a buy."""
        with self.engine.begin() as conn:
            result = conn.execute(update(self.table).where(
                self.table.c.userref == self.userref,
                self.table.c.sell_txid == sell_txid,
                self.table.c.phase == "ready",
            ).values(phase="uncertain"))
            return result.rowcount == 1

    def complete(self, sell_txid: str, followup_txid: str) -> bool:
        if not followup_txid:
            raise ValueError("A confirmed follow-up txid is required")
        with self.engine.begin() as conn:
            result = conn.execute(update(self.table).where(
                self.table.c.userref == self.userref,
                self.table.c.sell_txid == sell_txid,
                self.table.c.phase == "uncertain",
            ).values(phase="submitted", followup_txid=followup_txid))
            return result.rowcount == 1

    def list_ready(self) -> list[dict]:
        with self.engine.connect() as conn:
            return [dict(row) for row in conn.execute(select(self.table).where(
                self.table.c.userref == self.userref,
                self.table.c.phase == "ready",
            )).mappings()]

    def list_uncertain(self) -> list[dict]:
        """Return claims needing exchange reconciliation; never resubmit them."""
        with self.engine.connect() as conn:
            return [dict(row) for row in conn.execute(select(self.table).where(
                self.table.c.userref == self.userref,
                self.table.c.phase == "uncertain",
            )).mappings()]

    def get(self, sell_txid: str) -> dict | None:
        with self.engine.connect() as conn:
            row = conn.execute(select(self.table).where(
                self.table.c.userref == self.userref,
                self.table.c.sell_txid == sell_txid,
            )).mappings().first()
            return dict(row) if row is not None else None
