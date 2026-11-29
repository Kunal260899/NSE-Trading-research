from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Literal


@dataclass(frozen=True, slots=True)
class MarketTick:
    """Normalized last-traded-price event from any data provider.

    `timestamp` is the provider/exchange event time. `received_at` is when our
    process received the event. Use timezone-aware datetimes in UTC internally.

    Volume handling:
      * Prefer `cumulative_volume` when the provider supplies cumulative traded
        volume for the session. The processor converts it to a positive delta.
      * Otherwise use `volume_delta` only when it represents a unique trade or
        an explicitly incremental volume update, not a repeated quote snapshot.
      * Do not populate both from the same source event unless cumulative volume
        is intended to take precedence.
    """

    symbol: str
    exchange: str
    timestamp: datetime
    received_at: datetime
    last_price: float
    volume_delta: int | None = None
    cumulative_volume: int | None = None
    event_id: str | None = None
    provider: str = "simulation"

    def __post_init__(self) -> None:
        if not self.symbol.strip():
            raise ValueError("symbol cannot be empty")
        if not self.exchange.strip():
            raise ValueError("exchange cannot be empty")
        if self.last_price <= 0:
            raise ValueError("last_price must be positive")
        if self.volume_delta is not None and self.volume_delta < 0:
            raise ValueError("volume_delta cannot be negative")
        if self.cumulative_volume is not None and self.cumulative_volume < 0:
            raise ValueError("cumulative_volume cannot be negative")
        if self.timestamp.tzinfo is None or self.timestamp.utcoffset() is None:
            raise ValueError("timestamp must be timezone-aware")
        if self.received_at.tzinfo is None or self.received_at.utcoffset() is None:
            raise ValueError("received_at must be timezone-aware")


@dataclass(frozen=True, slots=True)
class Candle:
    symbol: str
    exchange: str
    timeframe_seconds: int
    start_time: datetime
    end_time: datetime
    open: float
    high: float
    low: float
    close: float
    volume: int
    tick_count: int
    provider: str


@dataclass(frozen=True, slots=True)
class FeedHealth:
    provider: str
    connected: bool
    last_event_at: datetime | None
    last_received_at: datetime | None
    seconds_since_last_received: float | None
    stale: bool
    received_events: int
    rejected_events: int
    duplicate_events: int


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


VolumeSource = Literal["cumulative", "delta", "none"]
