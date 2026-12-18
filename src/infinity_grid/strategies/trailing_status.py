"""Read-only status text for the hourly Telegram message of the trailing strategy.

Nothing here talks to Kraken or changes state; it only formats values the
strategy already holds.
"""
import os
from collections import Counter
from collections.abc import Mapping, Sequence
from decimal import Decimal
from math import isfinite

STATUS_INTERVAL_ENV = "INFINITY_GRID_TRAILING_STATUS_INTERVAL_SECONDS"
DEFAULT_STATUS_INTERVAL = 3600.0
MIN_STATUS_INTERVAL = 60.0

_BLOCKED_PHASES = ("canceled", "expired", "rejected")
_UNCLEAR_PHASES = ("unknown", "submitting")


def status_interval_seconds(environ: Mapping[str, str] | None = None) -> float:
    """Seconds between status messages; 0 disables them. Invalid input -> 3600."""
    env = os.environ if environ is None else environ
    raw = env.get(STATUS_INTERVAL_ENV)
    if raw is None or not raw.strip():
        return DEFAULT_STATUS_INTERVAL
    try:
        value = float(raw)
    except ValueError:
        return DEFAULT_STATUS_INTERVAL
    if not isfinite(value):
        return DEFAULT_STATUS_INTERVAL
    if value <= 0:
        return 0.0
    return max(value, MIN_STATUS_INTERVAL)


def build_status_message(*, name: str, live: bool, ticker, base: str, quote: str,
                         positions: Sequence, open_buys: int, investment: float,
                         max_investment: float) -> str:
    """Compact status text. ``positions`` are trailing positions (state + sell intent)."""
    phases = Counter(p.sell.phase.value for p in positions)
    held = sum((p.sell.requested_volume - p.sell.executed_volume for p in positions), Decimal(0))
    price = Decimal(str(ticker)) if ticker else None

    body = [
        f"Kurs: {price:.2f} {quote}" if price else "Kurs: noch nicht verfügbar",
        f"Offene Kauforders: {open_buys}",
    ]
    if positions:
        detail = ", ".join(f"{phase}: {count}" for phase, count in sorted(phases.items()))
        body.append(f"Positionen: {len(positions)} ({detail}), gehalten {held:.8f} {base}")
    else:
        body.append("Positionen: keine")
    body.append(f"Engagement: {float(investment):.2f} / {float(max_investment):.2f} {quote}")

    watching = [p for p in positions if p.sell.phase.value == "watching"]
    if watching:
        nearest = min(watching, key=lambda p: p.trailing.activation_price)
        target = nearest.trailing.activation_price
        line = f"Nächstes Ziel (Trailing-Start): {target:.2f} {quote}"
        if price:
            line += f" ({(target / price - 1) * 100:+.2f} %)"
        body.append(line)
    active = phases.get("open", 0) + phases.get("partially_filled", 0)
    if active:
        body.append(f"Aktive Trailing-Verkäufe bei Kraken: {active}")
    if any(phases.get(p, 0) for p in _UNCLEAR_PHASES):
        body.append("⚠️ Verkaufsbestätigung unklar, Grid pausiert. Bitte Kraken prüfen.")
    if any(phases.get(p, 0) for p in _BLOCKED_PHASES):
        body.append("⚠️ Verkauf beendet mit Restmenge, manuell prüfen.")

    header = f"📊 {name} ({base}/{quote}), {'LIVE' if live else 'DRY-RUN'}"
    last = len(body) - 1
    return "\n".join([header] + [("└ " if i == last else "├ ") + text for i, text in enumerate(body)])
