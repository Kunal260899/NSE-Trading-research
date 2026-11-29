from __future__ import annotations

import argparse
import asyncio
import logging
import os
from pathlib import Path

from trading_assistant.market.universe import load_nifty200
from trading_assistant.market.timezones import format_ist
from trading_assistant.providers.upstox.auth import load_env_file
from trading_assistant.providers.upstox.instruments import UpstoxInstrumentMapper
from trading_assistant.providers.upstox.market_data import UpstoxMarketDataProvider
from trading_assistant.streaming.candle_aggregator import CandleAggregator
from trading_assistant.streaming.feed_health import FeedHealthMonitor
from trading_assistant.streaming.tick_processor import TickProcessor


async def run(args: argparse.Namespace) -> None:
    project_root = Path(__file__).resolve().parents[1]
    load_env_file(project_root / ".env")
    access_token = os.getenv("UPSTOX_ACCESS_TOKEN", "").strip()
    if not access_token:
        raise RuntimeError(
            "UPSTOX_ACCESS_TOKEN is missing. Run: python scripts/upstox_auth.py"
        )

    universe = load_nifty200(project_root / "config" / "nifty200.csv")
    symbols = [item.symbol for item in universe]
    mapper = UpstoxInstrumentMapper()
    print("Downloading Upstox NSE instrument master...")
    count = await asyncio.to_thread(mapper.refresh)
    mapped = mapper.resolve_universe(symbols)
    print(f"Loaded {count:,} Upstox NSE equity mappings; resolved {len(mapped)} Nifty 200 stocks.")

    aggregator = CandleAggregator(
        timeframes_seconds=(1, 60, 300),
        allowed_lateness_seconds=2,
    )
    health = FeedHealthMonitor("upstox", stale_after_seconds=10)
    processor = TickProcessor(aggregator, health)
    provider = UpstoxMarketDataProvider(
        access_token,
        mapper,
        mode=args.mode,
        queue_size=50_000,
    )
    await provider.subscribe(symbols)

    try:
        await provider.connect()
        health.set_connected(True)
        print(
            f"Connected. Listening to {len(symbols)} NSE stocks in {args.mode!r} mode. "
            "Observation only; no orders can be placed by this program."
        )
        async for tick in provider.stream():
            candles = processor.process(tick)
            for candle in candles:
                print(
                    f"{format_ist(candle.end_time)} | {candle.symbol:<14} | "
                    f"{candle.timeframe_seconds:>3}s | O {candle.open:.2f} "
                    f"H {candle.high:.2f} L {candle.low:.2f} C {candle.close:.2f} "
                    f"V {candle.volume}"
                )
    finally:
        health.set_connected(False)
        await provider.disconnect()
        for candle in processor.flush():
            print(
                f"{format_ist(candle.end_time)} | {candle.symbol:<14} | "
                f"{candle.timeframe_seconds:>3}s | O {candle.open:.2f} "
                f"H {candle.high:.2f} L {candle.low:.2f} C {candle.close:.2f} "
                f"V {candle.volume}"
            )
        print("Feed health:", health.snapshot())
        print("Provider queue drops:", provider.dropped_events)


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Connect to Upstox Market Data Feed V3 in observation-only mode."
    )
    parser.add_argument(
        "--mode", choices=("ltpc", "full"), default="full",
        help="Use full for LTP plus volume/depth metadata (default: full).",
    )
    parser.add_argument("--log-level", default="INFO")
    args = parser.parse_args()
    logging.basicConfig(
        level=getattr(logging, args.log_level.upper(), logging.INFO),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    try:
        asyncio.run(run(args))
    except KeyboardInterrupt:
        print("\nStopped by user.")


if __name__ == "__main__":
    main()
