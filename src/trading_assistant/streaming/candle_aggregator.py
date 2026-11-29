from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from heapq import heappop, heappush
from typing import Iterable

from trading_assistant.market.models import Candle, MarketTick
from trading_assistant.streaming.volume import VolumeDeltaTracker


@dataclass(slots=True)
class _TickRecord:
    tick: MarketTick
    volume: int


@dataclass(slots=True)
class _CandleBuilder:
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

    @classmethod
    def from_tick(
        cls, tick: MarketTick, timeframe_seconds: int, start: datetime, volume: int
    ) -> _CandleBuilder:
        return cls(
            symbol=tick.symbol,
            exchange=tick.exchange,
            timeframe_seconds=timeframe_seconds,
            start_time=start,
            end_time=start + timedelta(seconds=timeframe_seconds),
            open=tick.last_price,
            high=tick.last_price,
            low=tick.last_price,
            close=tick.last_price,
            volume=volume,
            tick_count=1,
            provider=tick.provider,
        )

    def add(self, tick: MarketTick, volume: int) -> None:
        self.high = max(self.high, tick.last_price)
        self.low = min(self.low, tick.last_price)
        self.close = tick.last_price
        self.volume += volume
        self.tick_count += 1

    def freeze(self) -> Candle:
        return Candle(
            symbol=self.symbol,
            exchange=self.exchange,
            timeframe_seconds=self.timeframe_seconds,
            start_time=self.start_time,
            end_time=self.end_time,
            open=self.open,
            high=self.high,
            low=self.low,
            close=self.close,
            volume=self.volume,
            tick_count=self.tick_count,
            provider=self.provider,
        )


class CandleAggregator:
    """Build event-time candles from normalized market ticks.

    Events are buffered per instrument and released when the event-time
    watermark passes their timestamp. This allows a small amount of out-of-order
    delivery. Late events arriving after a candle has been finalized are
    rejected rather than silently rewriting a candle already used for a signal.

    Empty intervals are intentionally not fabricated. A missing candle means
    no eligible trade-price events were received for that interval.
    """

    def __init__(
        self,
        timeframes_seconds: Iterable[int] = (1, 60, 300),
        allowed_lateness_seconds: float = 2.0,
    ) -> None:
        timeframes = sorted(set(timeframes_seconds))
        if not timeframes or any(value <= 0 for value in timeframes):
            raise ValueError("timeframes_seconds must contain positive integers")
        if allowed_lateness_seconds < 0:
            raise ValueError("allowed_lateness_seconds cannot be negative")

        self.timeframes = tuple(timeframes)
        self.allowed_lateness = timedelta(seconds=allowed_lateness_seconds)
        self._queues: dict[tuple[str, str], list[tuple[datetime, int, _TickRecord]]] = {}
        self._max_event_time: dict[tuple[str, str], datetime] = {}
        self._last_finalized_end: dict[tuple[str, str, int], datetime] = {}
        self._builders: dict[tuple[str, str, int], _CandleBuilder] = {}
        self._sequence = 0
        self._volume = VolumeDeltaTracker()
        self.rejected_late_events = 0

    @staticmethod
    def _bucket_start(timestamp: datetime, timeframe_seconds: int) -> datetime:
        epoch = timestamp.timestamp()
        bucket_epoch = int(epoch // timeframe_seconds) * timeframe_seconds
        return datetime.fromtimestamp(bucket_epoch, tz=timezone.utc)

    def add_tick(self, tick: MarketTick) -> list[Candle]:
        key = (tick.exchange, tick.symbol)
        max_seen = self._max_event_time.get(key)
        if max_seen is not None:
            # Reject events older than the finalized horizon for every timeframe.
            oldest_allowed = max_seen - self.allowed_lateness
            if tick.timestamp < oldest_allowed:
                self.rejected_late_events += 1
                return []

        self._max_event_time[key] = max(
            tick.timestamp, self._max_event_time.get(key, tick.timestamp)
        )
        queue = self._queues.setdefault(key, [])
        self._sequence += 1
        record = _TickRecord(tick=tick, volume=0)
        heappush(queue, (tick.timestamp, self._sequence, record))

        watermark = self._max_event_time[key] - self.allowed_lateness
        return self._release_until(key, watermark)

    def _release_until(self, key: tuple[str, str], watermark: datetime) -> list[Candle]:
        queue = self._queues[key]
        emitted: list[Candle] = []
        while queue and queue[0][0] <= watermark:
            _, _, record = heappop(queue)
            emitted.extend(self._apply_record(record))

        # A candle can be complete even if no trade arrives in the next bucket.
        # Finalize it when the watermark passes its exclusive end time.
        for builder_key, builder in list(self._builders.items()):
            if builder_key[:2] == key and builder.end_time <= watermark:
                emitted.append(builder.freeze())
                self._last_finalized_end[builder_key] = builder.end_time
                del self._builders[builder_key]
        return emitted

    def _apply_record(self, record: _TickRecord) -> list[Candle]:
        tick = record.tick
        # Calculate cumulative-volume deltas after event-time ordering, not on
        # arrival, so mildly out-of-order packets cannot corrupt volume.
        record.volume = self._volume.get_delta(tick)
        emitted: list[Candle] = []
        for timeframe in self.timeframes:
            start = self._bucket_start(tick.timestamp, timeframe)
            end = start + timedelta(seconds=timeframe)
            key = (tick.exchange, tick.symbol, timeframe)
            last_end = self._last_finalized_end.get(key)
            if last_end is not None and start < last_end:
                self.rejected_late_events += 1
                continue

            builder = self._builders.get(key)
            if builder is None:
                self._builders[key] = _CandleBuilder.from_tick(
                    tick, timeframe, start, record.volume
                )
            elif builder.start_time == start:
                builder.add(tick, record.volume)
            elif start > builder.start_time:
                emitted.append(builder.freeze())
                self._last_finalized_end[key] = builder.end_time
                self._builders[key] = _CandleBuilder.from_tick(
                    tick, timeframe, start, record.volume
                )
            else:
                self.rejected_late_events += 1
        return emitted

    def flush(self, force: bool = False) -> list[Candle]:
        """Release buffered events; force=True also finalizes open candles.

        Use force=True at end of a session or in deterministic tests. During a
        live session, normal watermarking should finalize candles automatically.
        """
        emitted: list[Candle] = []
        for key in list(self._queues):
            if force:
                while self._queues[key]:
                    _, _, record = heappop(self._queues[key])
                    emitted.extend(self._apply_record(record))
            elif key in self._max_event_time:
                emitted.extend(
                    self._release_until(key, self._max_event_time[key] - self.allowed_lateness)
                )

        if force:
            for key, builder in list(self._builders.items()):
                emitted.append(builder.freeze())
                self._last_finalized_end[key] = builder.end_time
                del self._builders[key]
        return sorted(emitted, key=lambda candle: (candle.start_time, candle.symbol, candle.timeframe_seconds))
