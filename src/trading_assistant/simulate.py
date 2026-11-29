from __future__ import annotations

from datetime import datetime, timedelta, timezone

from trading_assistant.market.models import MarketTick
from trading_assistant.market.timezones import format_ist
from trading_assistant.streaming.candle_aggregator import CandleAggregator
from trading_assistant.streaming.feed_health import FeedHealthMonitor
from trading_assistant.streaming.tick_processor import TickProcessor


def run_demo() -> None:
    start = datetime(2026, 11, 16, 3, 45, tzinfo=timezone.utc)  # 09:15 IST
    aggregator = CandleAggregator((1, 60, 300), allowed_lateness_seconds=0)
    health = FeedHealthMonitor("simulation", stale_after_seconds=10)
    health.set_connected(True)
    processor = TickProcessor(aggregator, health)

    samples = [
        (0.120, 250.10, 100),
        (0.310, 250.20, 115),
        (0.760, 250.15, 145),
        (1.050, 250.30, 155),
        (1.800, 250.40, 180),
        (2.100, 250.35, 200),
        (61.100, 251.00, 240),
        (62.100, 250.80, 260),
    ]

    for index, (offset, price, cumulative_volume) in enumerate(samples):
        event_time = start + timedelta(seconds=offset)
        tick = MarketTick(
            symbol="RELIANCE",
            exchange="NSE",
            timestamp=event_time,
            received_at=event_time + timedelta(milliseconds=35),
            last_price=price,
            cumulative_volume=cumulative_volume,
            event_id=f"demo-{index}",
            provider="simulation",
        )
        for candle in processor.process(tick):
            print(f"{format_ist(candle.end_time)} | {candle.symbol} | {candle.timeframe_seconds}s | C {candle.close:.2f}")

    for candle in processor.flush():
        print(f"{format_ist(candle.end_time)} | {candle.symbol} | {candle.timeframe_seconds}s | C {candle.close:.2f}")

    print("Feed health:", health.snapshot(now=start + timedelta(seconds=70)))


if __name__ == "__main__":
    run_demo()
