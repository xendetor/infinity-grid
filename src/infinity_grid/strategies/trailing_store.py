"""Crash-resilient SQLite persistence for trailing observations.

This store does not submit exchange orders. A live adapter must reconcile
pending orders with Kraken before attempting submission or retry.
"""
from dataclasses import replace
from decimal import Decimal
from pathlib import Path
import sqlite3

from infinity_grid.strategies.trailing_state import TrailingState


class TrailingStore:
    def __init__(self, path: str | Path):
        self.path = str(path)

    def _connect(self):
        connection = sqlite3.connect(self.path, timeout=30)
        connection.execute("PRAGMA busy_timeout=30000")
        return connection

    def initialize(self) -> None:
        with self._connect() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS dynamic_trailing_positions (
                buy_txid TEXT PRIMARY KEY,
                entry_price TEXT NOT NULL,
                target_percent TEXT NOT NULL,
                trail_percent TEXT NOT NULL,
                peak TEXT,
                armed INTEGER NOT NULL CHECK(armed IN (0,1)),
                sell_pending INTEGER NOT NULL CHECK(sell_pending IN (0,1)),
                revision INTEGER NOT NULL DEFAULT 0
            )""")

    def create(self, state: TrailingState) -> bool:
        with self._connect() as db:
            cursor = db.execute("""INSERT OR IGNORE INTO dynamic_trailing_positions
                (buy_txid, entry_price, target_percent, trail_percent, peak, armed, sell_pending)
                VALUES (?, ?, ?, ?, ?, ?, ?)""", (
                state.buy_txid, str(state.entry_price), str(state.target_percent),
                str(state.trail_percent), str(state.peak) if state.peak is not None else None,
                int(state.armed), int(state.sell_pending)))
            return cursor.rowcount == 1

    def get(self, buy_txid: str) -> tuple[TrailingState, int] | None:
        with self._connect() as db:
            row = db.execute("""SELECT entry_price, target_percent, trail_percent,
                peak, armed, sell_pending, revision FROM dynamic_trailing_positions
                WHERE buy_txid = ?""", (buy_txid,)).fetchone()
        if row is None:
            return None
        entry, target, trail, peak, armed, pending, revision = row
        return (TrailingState(buy_txid, Decimal(entry), Decimal(target), Decimal(trail),
                              Decimal(peak) if peak is not None else None,
                              bool(armed), bool(pending)), revision)

    def observe(self, buy_txid: str, price: Decimal, expected_revision: int) -> tuple[bool, bool]:
        """Atomically persist a tick; return (updated, sell_signal).

        False means the caller must reload state before another attempt.
        The signal is an intent, NOT permission to submit a duplicate order.
        """
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("""SELECT entry_price, target_percent, trail_percent,
                peak, armed, sell_pending, revision FROM dynamic_trailing_positions
                WHERE buy_txid = ?""", (buy_txid,)).fetchone()
            if row is None or row[6] != expected_revision:
                return False, False
            entry, target, trail, peak, armed, pending, _ = row
            state = TrailingState(buy_txid, Decimal(entry), Decimal(target), Decimal(trail),
                                  Decimal(peak) if peak is not None else None,
                                  bool(armed), bool(pending))
            next_state, signal = state.observe(price)
            cursor = db.execute("""UPDATE dynamic_trailing_positions SET
                peak=?, armed=?, sell_pending=?, revision=revision+1
                WHERE buy_txid=? AND revision=?""", (
                str(next_state.peak) if next_state.peak is not None else None,
                int(next_state.armed), int(next_state.sell_pending),
                buy_txid, expected_revision))
            return cursor.rowcount == 1, signal if cursor.rowcount == 1 else False
