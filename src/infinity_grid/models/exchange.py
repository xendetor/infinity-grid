# -*- mode: python; coding: utf-8 -*-
#
# Copyright (C) 2025 Benjamin Thomas Schwertfeger
# All rights reserved.
# https://<scrubbed-url-domain>/btschwertfeger
#
"""Exchange models and schemas for the Infinity Grid trading bot."""
from __future__ import annotations

from typing import Self

from pydantic import BaseModel, Field, field_validator, model_validator


class ExchangeDomain(BaseModel):
    EXCHANGE: str
    BUY: str
    SELL: str
    OPEN: str
    CLOSED: str
    CANCELED: str
    EXPIRED: str
    PENDING: str


class AssetPairInfoSchema(BaseModel):
    """Exchange asset pair metadata; preserve existing adapter API."""
    base: str
    quote: str
    aclass_base: str
    aclass_quote: str
    lot_decimals: int
    cost_decimals: int
    # Kraken supplies this in AssetPairs. Optional for other exchanges,
    # but native trailing validation fails closed if it is unavailable.
    ordermin: str | None = None


class FeeScheduleTierSchema(BaseModel):
    maker_fee: float


class FeeScheduleSchema(BaseModel):
    pair: str
    tiers: list[FeeScheduleTierSchema] = Field(..., min_length=1)


class OrderInfoSchema(BaseModel):
    pair: str = Field(..., min_length=1, description="Asset pair name")
    price: float = Field(..., ge=0, description="Order price")
    ordertype: str | None = None
    client_order_id: str | None = None
    side: str = Field(..., description="Order side (buy/sell)")
    status: str = Field(..., description="Order status")
    txid: str = Field(..., min_length=1, description="Transaction ID")
    userref: int = Field(..., ge=0, description="User reference number")
    vol_exec: float = Field(..., ge=0, description="Volume executed")
    vol: float = Field(..., gt=0, description="Total volume")

    @model_validator(mode="after")
    def validate_volume_relationship(self: Self) -> Self:
        if self.price == 0 and self.ordertype != "trailing-stop":
            raise ValueError("Only an unexecuted trailing stop can have a zero price")
        if self.price == 0 and self.vol_exec > 0:
            raise ValueError("Executed volume requires a positive price")
        if self.vol_exec > self.vol:
            raise ValueError(
                f"Executed volume ({self.vol_exec}) cannot exceed total volume ({self.vol})",
            )
        return self

    @field_validator("pair")
    def clean_pair(cls: OrderInfoSchema, v: str) -> str:  # noqa: N805
        return v.replace("/", "")


class PairBalanceSchema(BaseModel):
    base_balance: float = Field(..., ge=0, description="Base asset balance")
    quote_balance: float = Field(..., ge=0, description="Quote asset balance")
    base_available: float = Field(..., ge=0, description="Available base asset balance")
    quote_available: float = Field(..., ge=0, description="Available quote asset balance")


class AssetBalanceSchema(BaseModel):
    asset: str = Field(..., min_length=1, description="Asset name")
    balance: float = Field(..., ge=0, description="Current balance")
    hold_trade: float = Field(..., ge=0, description="Balance held in trades")


class CreateOrderResponseSchema(BaseModel):
    txid: str = Field(..., min_length=1, description="Transaction ID of the created order")


class TickerUpdateSchema(BaseModel):
    symbol: str = Field(..., min_length=1, description="Trading pair symbol")
    last: float = Field(..., gt=0, description="Last traded price")


class ExecutionsUpdateSchema(BaseModel):
    order_id: str = Field(..., min_length=1, description="Order ID")
    exec_type: str = Field(..., description="Execution type")


class OnMessageSchema(BaseModel):
    channel: str = Field(..., min_length=1, description="Message channel")
    type: str | None = Field(None, description="Message type")
    ticker_data: TickerUpdateSchema | None = None
    executions: list[ExecutionsUpdateSchema] | None = None
