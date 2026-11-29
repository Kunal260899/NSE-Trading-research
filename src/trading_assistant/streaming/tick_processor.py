from __future__ import annotations

from collections import deque
from datetime import datetime, timezone

from trading_assistant.market.models import MarketTick
from trading_assistant.streaming.candle_aggregator import CandleAggregator
from trading_assistant.streaming.feed_health import FeedHealthMonitor


class TickProcessor:
    """Validate, deduplicate and route events into the candle aggregator."""

    def __init__(
        self,
        aggregator: CandleAggregator,
        health: FeedHealthMonitor,
        dedupe_window: int = 100_000,
    ) -> None:
        if dedupe_window <= 0:
            raise ValueError("dedupe_window must be positive")
        self.aggregator = aggregator
        self.health = health
        self._dedupe_window = dedupe_window
        self._seen_ids: set[tuple[str, str, str]] = set()
        self._seen_order: deque[tuple[str, str, str]] = deque()

    def process(self, tick: MarketTick) -> list:
        if tick.provider != self.health.provider:
            self.health.record_rejected()
            return []

        if tick.event_id is not None:
            dedupe_key = (tick.provider, tick.symbol, tick.event_id)
            if dedupe_key in self._seen_ids:
                self.health.record_duplicate()
                return []
            self._seen_ids.add(dedupe_key)
            self._seen_order.append(dedupe_key)
            while len(self._seen_order) > self._dedupe_window:
                expired = self._seen_order.popleft()
                self._seen_ids.discard(expired)

        self.health.record_event(tick.timestamp, tick.received_at)
        return self.aggregator.add_tick(tick)

    def flush(self) -> list:
        return self.aggregator.flush(force=True)
