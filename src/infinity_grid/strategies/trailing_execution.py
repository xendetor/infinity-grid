"""Pure durable, fail-closed state transitions for trailing sell intents."""
from dataclasses import dataclass, replace
from decimal import Decimal
from enum import Enum


class SellPhase(str, Enum):
    WATCHING = "watching"
    TRIGGERED = "triggered"
    SUBMITTING = "submitting"
    OPEN = "open"
    PARTIALLY_FILLED = "partially_filled"
    FILLED = "filled"
    UNKNOWN = "unknown"
    CANCELED = "canceled"
    EXPIRED = "expired"
    REJECTED = "rejected"


@dataclass(frozen=True)
class SellIntent:
    buy_txid: str
    client_reference: str
    requested_volume: Decimal
    phase: SellPhase = SellPhase.WATCHING
    exchange_txid: str | None = None
    executed_volume: Decimal = Decimal("0")

    def __post_init__(self) -> None:
        if not self.buy_txid or not self.client_reference:
            raise ValueError("buy_txid and client_reference are required")
        if not self.requested_volume.is_finite() or self.requested_volume <= 0:
            raise ValueError("requested_volume must be finite and positive")
        if not self.executed_volume.is_finite() or not 0 <= self.executed_volume <= self.requested_volume:
            raise ValueError("invalid executed_volume")
        if self.phase in (SellPhase.OPEN, SellPhase.PARTIALLY_FILLED, SellPhase.FILLED, SellPhase.CANCELED, SellPhase.EXPIRED) and not self.exchange_txid:
            raise ValueError("exchange-confirmed states require exchange_txid")
        if self.phase is SellPhase.FILLED and self.executed_volume != self.requested_volume:
            raise ValueError("filled state requires full execution")
        if self.phase in (SellPhase.CANCELED, SellPhase.EXPIRED, SellPhase.REJECTED) and self.executed_volume == self.requested_volume:
            raise ValueError("terminal incomplete state cannot be fully filled")

    @property
    def may_submit(self) -> bool:
        return self.phase is SellPhase.TRIGGERED

    def trigger(self) -> "SellIntent":
        return replace(self, phase=SellPhase.TRIGGERED) if self.phase is SellPhase.WATCHING else self

    def begin_submission(self) -> "SellIntent":
        if not self.may_submit:
            raise ValueError("cannot submit without a fresh trigger")
        return replace(self, phase=SellPhase.SUBMITTING)

    def submission_uncertain(self) -> "SellIntent":
        if self.phase is not SellPhase.SUBMITTING:
            raise ValueError("only submitting orders may become uncertain")
        return replace(self, phase=SellPhase.UNKNOWN)

    def confirm_order(self, exchange_txid: str) -> "SellIntent":
        if self.phase not in (SellPhase.SUBMITTING, SellPhase.UNKNOWN):
            raise ValueError("unexpected order confirmation")
        if not exchange_txid:
            raise ValueError("exchange_txid required")
        return replace(self, phase=SellPhase.OPEN, exchange_txid=exchange_txid)

    def reject_submission(self) -> "SellIntent":
        """Use only with definitive exchange rejection, never with a timeout."""
        if self.phase is not SellPhase.SUBMITTING:
            raise ValueError("rejection requires submitting phase")
        return replace(self, phase=SellPhase.REJECTED)

    def reconcile_fill(self, cumulative_volume: Decimal) -> "SellIntent":
        if self.phase not in (SellPhase.OPEN, SellPhase.PARTIALLY_FILLED, SellPhase.FILLED):
            raise ValueError("cannot reconcile unconfirmed order")
        if not cumulative_volume.is_finite() or not self.executed_volume <= cumulative_volume <= self.requested_volume:
            raise ValueError("invalid or decreasing cumulative fill")
        phase = (SellPhase.FILLED if cumulative_volume == self.requested_volume else
                 SellPhase.PARTIALLY_FILLED if cumulative_volume > 0 else SellPhase.OPEN)
        return replace(self, phase=phase, executed_volume=cumulative_volume)

    def reconcile_terminal(self, status: SellPhase, cumulative_volume: Decimal) -> "SellIntent":
        """Preserve any partial execution, but never retry the unfilled remainder."""
        if status not in (SellPhase.CANCELED, SellPhase.EXPIRED):
            raise ValueError("invalid terminal status")
        if self.phase not in (SellPhase.OPEN, SellPhase.PARTIALLY_FILLED):
            raise ValueError("terminal reconciliation requires confirmed order")
        if not cumulative_volume.is_finite() or not self.executed_volume <= cumulative_volume < self.requested_volume:
            raise ValueError("invalid terminal cumulative volume")
        return replace(self, phase=status, executed_volume=cumulative_volume)
