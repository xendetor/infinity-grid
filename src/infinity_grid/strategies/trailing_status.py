"""Read-only Telegram texts of the trailing strategy.

Nothing here talks to Kraken or changes state; it only formats values the
strategy already holds. The texts avoid the characters _ * ` [ < > & so they
are safe with every Telegram parse mode.
"""
import os
from collections import Counter
from collections.abc import Mapping, Sequence
from decimal import Decimal
from math import isfinite

STATUS_INTERVAL_ENV = "INFINITY_GRID_TRAILING_STATUS_INTERVAL_SECONDS"
DEFAULT_STATUS_INTERVAL = 3600.0
MIN_STATUS_INTERVAL = 60.0
MAX_ITEMS_PER_GROUP = 8

# Order and short labels for the one-line position summary.
_SUMMARY = (
    ("watching", "wartend"), ("triggered", "Start erreicht"), ("open", "Trailing aktiv"),
    ("partially_filled", "teilweise verkauft"), ("submitting", "wird gesendet"),
    ("unknown", "unklar"), ("canceled", "abgebrochen"), ("expired", "abgelaufen"),
    ("rejected", "abgelehnt"), ("filled", "verkauft"),
)
_ACTIVE = ("open", "partially_filled")
_UNCLEAR = ("unknown", "submitting")
_BLOCKED = ("canceled", "expired", "rejected")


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


# ---- formatting helpers -----------------------------------------------------------
def _dec(value) -> Decimal:
    return value if isinstance(value, Decimal) else Decimal(str(value))


def pct_text(value) -> str:
    """4.0 -> '4', 0.50 -> '0.5'."""
    return format(_dec(value).normalize(), "f")


def _price(value) -> str:
    return f"{_dec(value):.2f}"


def _volume(value) -> str:
    return format(_dec(value).normalize(), "f")


def _change(new, old) -> Decimal:
    return (_dec(new) / _dec(old) - 1) * 100


def _tree(header: str, lines: Sequence[str]) -> str:
    last = len(lines) - 1
    return "\n".join([header] + [("└ " if i == last else "├ ") + text for i, text in enumerate(lines)])


# ---- event messages ---------------------------------------------------------------
def buy_confirmed_message(*, label, buy_txid, entry_price, volume, base, quote,
                          target_percent, trail_percent) -> str:
    entry = _dec(entry_price)
    start = entry * (1 + _dec(target_percent) / 100)
    return _tree(f"✅ Kauf bestätigt: {label}", [
        f"Kauf-Order » {buy_txid}",
        f"Kaufpreis » {_price(entry)} {quote}",
        f"Menge » {_volume(volume)} {base}",
        f"Wartet auf Trailing-Start » {_price(start)} {quote} (+{pct_text(target_percent)} %)",
        f"Trailing-Abstand » {pct_text(trail_percent)} %",
    ])


def trailing_started_message(*, label, buy_txid, sell_txid, volume, entry_price,
                             trail_percent, ticker, base, quote) -> str:
    entry = _dec(entry_price)
    if ticker:
        now = f"{_price(ticker)} {quote} ({_change(ticker, entry):+.2f} % zum Einstieg)"
    else:
        now = "n/a"
    return _tree(f"📈 Trailing-Verkauf aktiv: {label}", [
        f"Kauf-Order » {buy_txid}",
        f"Verkaufs-Order » {sell_txid}",
        f"Menge » {_volume(volume)} {base}",
        f"Kaufpreis » {_price(entry)} {quote}",
        f"Abstand » {pct_text(trail_percent)} % unter dem Hoch",
        f"Kurs » {now}",
    ])


def sale_completed_message(*, label, buy_txid, sell_txid, volume, entry_price,
                           sell_price, base, quote) -> str:
    entry, sold, amount = _dec(entry_price), _dec(sell_price), _dec(volume)
    lines = [
        f"Kauf-Order » {buy_txid}",
        f"Verkaufs-Order » {sell_txid}",
        f"Menge » {_volume(amount)} {base}",
        f"Kaufpreis » {_price(entry)} {quote}",
    ]
    if sold > 0:
        gain = (sold - entry) * amount
        lines += [
            f"Verkaufspreis » {_price(sold)} {quote}",
            f"Gewinn » {_change(sold, entry):+.2f} % ({gain:+.2f} {quote}, brutto, vor Gebühren)",
        ]
    else:
        lines.append("Verkaufspreis » von Kraken nicht gemeldet, Gewinn bitte bei Kraken prüfen")
    return _tree(f"💰 Trailing-Verkauf ausgeführt: {label}", lines)


# ---- hourly status ----------------------------------------------------------------
def _group(positions, phases):
    return [p for p in positions if p.sell.phase.value in phases]


def _numbered(items, render):
    shown = items[:MAX_ITEMS_PER_GROUP]
    out = []
    for number, item in enumerate(shown, 1):
        out.extend(render(number, item))
    if len(items) > len(shown):
        out.append(f"… und {len(items) - len(shown)} weitere")
    return out


def _block(title, items, render):
    return "\n".join([title] + _numbered(items, render)) if items else None


def build_status_message(*, name: str, live: bool, ticker, base: str, quote: str,
                         positions: Sequence, open_buys: int, investment: float,
                         max_investment: float) -> str:
    """Status text: summary plus, per position, which buy waits for which trailing value."""
    phases = Counter(p.sell.phase.value for p in positions)
    held = sum((p.sell.requested_volume - p.sell.executed_volume for p in positions), Decimal(0))
    price = _dec(ticker) if ticker else None

    summary = [
        f"Kurs: {_price(price)} {quote}" if price else "Kurs: noch nicht verfügbar",
        f"Offene Kauforders: {open_buys}",
    ]
    if positions:
        detail = ", ".join(f"{label} {phases[key]}" for key, label in _SUMMARY if phases.get(key))
        text = f"Positionen: {len(positions)} ({detail})"
        if held > 0:
            text += f", gehalten {_volume(held)} {base}"
        summary.append(text)
    else:
        summary.append("Positionen: keine")
    summary.append(f"Engagement: {float(investment):.2f} / {float(max_investment):.2f} {quote}")

    def vs_entry(position):
        return f"Kurs {_change(price, position.trailing.entry_price):+.2f} % zum Einstieg" if price else None

    def render_waiting(number, p):
        start = p.trailing.activation_price
        lines = [
            f"{number}. Kauf-Order {p.trailing.buy_txid}",
            f"   {_volume(p.sell.requested_volume)} {base}, gekauft bei {_price(p.trailing.entry_price)} {quote}",
            f"   Trailing-Start bei {_price(start)} {quote} (+{pct_text(p.trailing.target_percent)} %)",
        ]
        if price:
            to_start = _change(start, price)
            note = "Start erreicht, Verkauf folgt" if to_start <= 0 else f"noch {to_start:.2f} % bis zum Start"
            lines.append(f"   {vs_entry(p)}, {note}")
        return lines

    def render_triggered(number, p):
        return [
            f"{number}. Kauf-Order {p.trailing.buy_txid}",
            f"   {_volume(p.sell.requested_volume)} {base}, gekauft bei {_price(p.trailing.entry_price)} {quote}",
            f"   Trailing-Start bei {_price(p.trailing.activation_price)} {quote} erreicht",
        ]

    def render_active(number, p):
        lines = [
            f"{number}. Kauf-Order {p.trailing.buy_txid}",
            f"   Verkaufs-Order {p.sell.exchange_txid}",
            f"   {_volume(p.sell.requested_volume)} {base}, gekauft bei {_price(p.trailing.entry_price)} {quote}, "
            f"Abstand {pct_text(p.trailing.trail_percent)} %",
        ]
        if p.sell.executed_volume > 0:
            lines.append(f"   Bereits verkauft: {_volume(p.sell.executed_volume)} von {_volume(p.sell.requested_volume)} {base}")
        if price:
            lines.append(f"   {vs_entry(p)}")
        return lines

    def render_plain(number, p):
        return [f"{number}. Kauf-Order {p.trailing.buy_txid}, {_volume(p.sell.requested_volume)} {base}, "
                f"verkauft {_volume(p.sell.executed_volume)}"]

    waiting = sorted(_group(positions, ("watching",)), key=lambda p: p.trailing.activation_price)
    by_entry = lambda group: sorted(group, key=lambda p: p.trailing.entry_price)  # noqa: E731
    blocks = [
        _block("⏳ Wartet auf Trailing-Start", waiting, render_waiting),
        _block("🔔 Trailing-Start erreicht", by_entry(_group(positions, ("triggered",))), render_triggered),
        _block("📈 Trailing aktiv bei Kraken", by_entry(_group(positions, _ACTIVE)), render_active),
        _block("⚠️ Verkaufsbestätigung unklar, Grid pausiert. Bitte Kraken prüfen",
               by_entry(_group(positions, _UNCLEAR)), render_plain),
        _block("⚠️ Verkauf beendet mit Restmenge, manuell prüfen",
               by_entry(_group(positions, _BLOCKED)), render_plain),
    ]
    header = f"📊 {name} ({base}/{quote}), {'LIVE' if live else 'DRY-RUN'}"
    return "\n\n".join([_tree(header, summary)] + [b for b in blocks if b])
