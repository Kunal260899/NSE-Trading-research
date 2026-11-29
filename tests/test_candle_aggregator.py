from datetime import timedelta

from trading_assistant.market.models import MarketTick
from trading_assistant.streaming.candle_aggregator import CandleAggregator


def make_tick(base_time, offset, price, cumulative, event_id):
    event_time = base_time + timedelta(seconds=offset)
    return MarketTick(
        symbol="RELIANCE",
        exchange="NSE",
        timestamp=event_time,
        received_at=event_time + timedelta(milliseconds=20),
        last_price=price,
        cumulative_volume=cumulative,
        event_id=event_id,
        provider="test",
    )


def test_aggregates_ohlc_and_cumulative_volume(base_time):
    aggregator = CandleAggregator((1,), allowed_lateness_seconds=0)
    aggregator.add_tick(make_tick(base_time, 0.1, 100, 1000, "a"))
    aggregator.add_tick(make_tick(base_time, 0.3, 102, 1010, "b"))
    aggregator.add_tick(make_tick(base_time, 0.8, 99, 1025, "c"))
    emitted = aggregator.add_tick(make_tick(base_time, 1.1, 101, 1030, "d"))

    assert len(emitted) == 1
    candle = emitted[0]
    assert candle.open == 100
    assert candle.high == 102
    assert candle.low == 99
    assert candle.close == 99
    assert candle.volume == 25
    assert candle.tick_count == 3
    assert candle.timeframe_seconds == 1


def test_out_of_order_events_within_lateness_are_sorted(base_time):
    aggregator = CandleAggregator((1,), allowed_lateness_seconds=2)
    aggregator.add_tick(make_tick(base_time, 0.8, 102, 1020, "later"))
    aggregator.add_tick(make_tick(base_time, 0.2, 100, 1000, "earlier"))
    emitted = aggregator.add_tick(make_tick(base_time, 3.1, 103, 1030, "watermark"))

    assert len(emitted) == 1
    assert emitted[0].open == 100
    assert emitted[0].close == 102
    assert emitted[0].high == 102
    assert emitted[0].low == 100


def test_rejects_too_late_event(base_time):
    aggregator = CandleAggregator((1,), allowed_lateness_seconds=1)
    aggregator.add_tick(make_tick(base_time, 5, 105, 1005, "new"))
    result = aggregator.add_tick(make_tick(base_time, 1, 101, 1001, "late"))
    assert result == []
    assert aggregator.rejected_late_events == 1


def test_does_not_fabricate_empty_candles(base_time):
    aggregator = CandleAggregator((1,), allowed_lateness_seconds=0)
    aggregator.add_tick(make_tick(base_time, 0.1, 100, 1000, "a"))
    emitted = aggregator.add_tick(make_tick(base_time, 3.1, 103, 1003, "b"))
    assert len(emitted) == 1
    assert emitted[0].start_time == base_time.replace(microsecond=0)


def test_emits_multiple_timeframes(base_time):
    aggregator = CandleAggregator((1, 60), allowed_lateness_seconds=0)
    aggregator.add_tick(make_tick(base_time, 0.1, 100, 1000, "a"))
    emitted = aggregator.add_tick(make_tick(base_time, 61.1, 101, 1010, "b"))
    assert {c.timeframe_seconds for c in emitted} == {1, 60}


def test_force_flush_emits_open_candles(base_time):
    aggregator = CandleAggregator((1, 60), allowed_lateness_seconds=2)
    aggregator.add_tick(make_tick(base_time, 0.1, 100, 1000, "a"))
    emitted = aggregator.flush(force=True)
    assert len(emitted) == 2
