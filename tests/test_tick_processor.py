from datetime import timedelta

from trading_assistant.market.models import MarketTick
from trading_assistant.streaming.candle_aggregator import CandleAggregator
from trading_assistant.streaming.feed_health import FeedHealthMonitor
from trading_assistant.streaming.tick_processor import TickProcessor


def make_tick(base_time, event_id, symbol="RELIANCE", provider="test"):
    return MarketTick(
        symbol=symbol,
        exchange="NSE",
        timestamp=base_time,
        received_at=base_time + timedelta(milliseconds=10),
        last_price=100,
        volume_delta=1,
        event_id=event_id,
        provider=provider,
    )


def test_deduplicates_same_event(base_time):
    health = FeedHealthMonitor("test")
    processor = TickProcessor(CandleAggregator((1,), 0), health)
    tick = make_tick(base_time, "same")
    processor.process(tick)
    processor.process(tick)
    assert health.received_events == 1
    assert health.duplicate_events == 1


def test_dedupe_key_includes_symbol(base_time):
    health = FeedHealthMonitor("test")
    processor = TickProcessor(CandleAggregator((1,), 0), health)
    processor.process(make_tick(base_time, "event-1", "RELIANCE"))
    processor.process(make_tick(base_time, "event-1", "TCS"))
    assert health.received_events == 2
    assert health.duplicate_events == 0


def test_rejects_wrong_provider(base_time):
    health = FeedHealthMonitor("test")
    processor = TickProcessor(CandleAggregator((1,), 0), health)
    processor.process(make_tick(base_time, "event-1", provider="other"))
    assert health.rejected_events == 1
    assert health.received_events == 0
