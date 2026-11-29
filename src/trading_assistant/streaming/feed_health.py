from __future__ import annotations

from datetime import datetime, timezone

from trading_assistant.market.models import FeedHealth


class FeedHealthMonitor:
    def __init__(self, provider: str, stale_after_seconds: float = 10.0) -> None:
        if stale_after_seconds <= 0:
            raise ValueError("stale_after_seconds must be positive")
        self.provider = provider
        self.stale_after_seconds = stale_after_seconds
        self.connected = False
        self.last_event_at: datetime | None = None
        self.last_received_at: datetime | None = None
        self.received_events = 0
        self.rejected_events = 0
        self.duplicate_events = 0

    def set_connected(self, connected: bool) -> None:
        self.connected = connected

    def record_event(self, event_time: datetime, received_at: datetime) -> None:
        self.received_events += 1
        self.last_event_at = event_time
        self.last_received_at = received_at

    def record_rejected(self) -> None:
        self.rejected_events += 1

    def record_duplicate(self) -> None:
        self.duplicate_events += 1

    def snapshot(self, now: datetime | None = None) -> FeedHealth:
        now = now or datetime.now(timezone.utc)
        if now.tzinfo is None or now.utcoffset() is None:
            raise ValueError("now must be timezone-aware")
        age = None
        if self.last_received_at is not None:
            age = max(0.0, (now - self.last_received_at).total_seconds())
        return FeedHealth(
            provider=self.provider,
            connected=self.connected,
            last_event_at=self.last_event_at,
            last_received_at=self.last_received_at,
            seconds_since_last_received=age,
            stale=(not self.connected) or age is None or age > self.stale_after_seconds,
            received_events=self.received_events,
            rejected_events=self.rejected_events,
            duplicate_events=self.duplicate_events,
        )
