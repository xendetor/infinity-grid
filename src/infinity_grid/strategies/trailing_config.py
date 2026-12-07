"""Validated configuration for the future GridHODL dynamic trailing strategy.

This module is intentionally independent of live order submission.
"""
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation


@dataclass(frozen=True)
class DynamicTrailingConfig:
    profit_target_percent: Decimal = Decimal("4.0")
    trailing_distance_percent: Decimal = Decimal("0.5")

    def __post_init__(self) -> None:
        for name in ("profit_target_percent", "trailing_distance_percent"):
            value = getattr(self, name)
            if not value.is_finite():
                raise ValueError(f"{name} must be finite")
        if self.profit_target_percent < 0:
            raise ValueError("profit_target_percent must not be negative")
        if not Decimal("0") < self.trailing_distance_percent < Decimal("100"):
            raise ValueError("trailing_distance_percent must be between 0 and 100")

    @classmethod
    def from_values(cls, profit_target_percent: str, trailing_distance_percent: str) -> "DynamicTrailingConfig":
        try:
            return cls(Decimal(profit_target_percent), Decimal(trailing_distance_percent))
        except (InvalidOperation, TypeError) as exc:
            raise ValueError("trailing settings must be valid decimal numbers") from exc
