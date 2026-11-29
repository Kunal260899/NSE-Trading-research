from __future__ import annotations

import argparse
import csv
import os
import sys
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from trading_assistant.features import compute_features  # noqa: E402
from trading_assistant.market.universe import load_nifty200  # noqa: E402
from trading_assistant.market.timezones import format_ist  # noqa: E402
from trading_assistant.providers.upstox.auth import load_env_file  # noqa: E402
from trading_assistant.providers.upstox.historical import (  # noqa: E402
    UpstoxHistoricalDataClient,
    UpstoxHistoricalDataError,
)
from trading_assistant.providers.upstox.instruments import UpstoxInstrumentMapper  # noqa: E402


def _default_lookback(unit: str, interval: int) -> int:
    if unit == "minutes":
        return 30 if interval <= 15 else 85
    if unit == "hours":
        return 85
    if unit == "days":
        return 400
    return 800


def _validate_range(unit: str, interval: int, lookback_days: int) -> None:
    if lookback_days < 1:
        raise ValueError("lookback-days must be at least 1")
    if unit == "minutes" and interval <= 15 and lookback_days > 31:
        raise ValueError(
            "Upstox V3 limits 1-15 minute history to about one month; use --lookback-days 30 or less"
        )
    if unit == "minutes" and interval > 15 and lookback_days > 92:
        raise ValueError("Upstox V3 minute intervals above 15 are limited to one quarter")
    if unit == "hours" and lookback_days > 92:
        raise ValueError("Upstox V3 hourly history is limited to one quarter")
    if unit == "days" and lookback_days > 3652:
        raise ValueError("Upstox V3 daily history is limited to one decade")


def save_candles(path: Path, candles) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as file:
        writer = csv.writer(file)
        writer.writerow(
            ["timestamp_utc", "symbol", "exchange", "timeframe_seconds", "open", "high", "low", "close", "volume"]
        )
        for candle in candles:
            writer.writerow(
                [
                    candle.start_time.isoformat(), candle.symbol, candle.exchange,
                    candle.timeframe_seconds, candle.open, candle.high, candle.low,
                    candle.close, candle.volume,
                ]
            )


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Fetch Upstox historical candles and run the feature calculations (read-only)."
    )
    parser.add_argument("--symbol", default="RELIANCE", help="NSE trading symbol (default: RELIANCE)")
    parser.add_argument("--unit", choices=("minutes", "hours", "days"), default="minutes")
    parser.add_argument("--interval", type=int, default=5, help="Candle interval (default: 5 minutes)")
    parser.add_argument("--lookback-days", type=int, help="Calendar days to fetch; defaults based on timeframe")
    parser.add_argument("--from-date", help="Explicit start date YYYY-MM-DD")
    parser.add_argument("--to-date", help="Explicit end date YYYY-MM-DD; defaults to today's India date")
    parser.add_argument("--output-dir", default="data/historical", help="Where historical CSV files are saved")
    args = parser.parse_args()

    try:
        interval = args.interval
        lookback_days = args.lookback_days or _default_lookback(args.unit, interval)
        _validate_range(args.unit, interval, lookback_days)
        to_date = date.fromisoformat(args.to_date) if args.to_date else datetime.now(ZoneInfo("Asia/Kolkata")).date()
        from_date = date.fromisoformat(args.from_date) if args.from_date else to_date - timedelta(days=lookback_days)
        if from_date > to_date:
            raise ValueError("from-date must be on or before to-date")
    except ValueError as exc:
        parser.error(str(exc))

    load_env_file(PROJECT_ROOT / ".env")
    token = os.getenv("UPSTOX_ACCESS_TOKEN", "").strip()
    if not token:
        print("UPSTOX_ACCESS_TOKEN is missing. Save an Upstox Analytics Token first:")
        print("  python scripts/set_upstox_token.py")
        return 2

    try:
        print("Downloading Upstox NSE instrument master...")
        mapper = UpstoxInstrumentMapper()
        count = mapper.refresh()
        instrument = mapper.resolve(args.symbol, "NSE")
        if instrument is None:
            raise RuntimeError(f"Symbol {args.symbol.upper()} was not found in the Upstox NSE instrument master")

        print(
            f"Fetching {args.symbol.upper()} {args.interval} {args.unit} candles "
            f"from {from_date} through {to_date}..."
        )
        client = UpstoxHistoricalDataClient(token)
        candles = client.get_candles(
            instrument.instrument_id,
            unit=args.unit,
            interval=interval,
            from_date=from_date,
            to_date=to_date,
            symbol=instrument.symbol,
        )
        if not candles:
            print("The API request succeeded, but no candles were returned for this range.")
            print("Try a wider date range or another liquid NSE symbol, such as HDFCBANK or INFY.")
            return 1

        output_dir = (PROJECT_ROOT / args.output_dir).resolve()
        filename = f"{instrument.symbol}_{args.unit}_{interval}_{from_date}_{to_date}.csv"
        output_path = output_dir / filename
        save_candles(output_path, candles)
        print(f"\nHistorical data retrieved successfully.")
        print(f"Instrument master records: {count:,}")
        print(f"Symbol: {instrument.symbol} ({instrument.instrument_id})")
        print(f"Candles: {len(candles):,}")
        print(f"First candle (IST): {format_ist(candles[0].start_time)}")
        print(f"Last candle (IST):  {format_ist(candles[-1].start_time)}")
        print(f"CSV saved: {output_path}")

        features = compute_features(candles)
        latest = features[-1]
        def show(value: float | None, decimals: int = 2) -> str:
            return f"{value:.{decimals}f}" if value is not None else "warming up / unavailable"

        print("\nLatest candle feature check:")
        print(f"Close:             {show(latest.close)}")
        print(f"EMA 20:            {show(latest.ema_20)}")
        print(f"EMA 50:            {show(latest.ema_50)}")
        print(f"EMA 200:           {show(latest.ema_200)}")
        print(f"RSI 14:            {show(latest.rsi_14)}")
        print(f"ATR 14:            {show(latest.atr_14)}")
        print(f"VWAP:              {show(latest.vwap)}")
        print(f"Relative volume:   {show(latest.relative_volume_20)}")
        print(f"Prior 20-bar high: {show(latest.prior_high_20)}")
        print("\nThis validates historical API access and feature calculations only.")
        print("It does not yet generate or backtest buy/sell signals; the signal and backtest engines are the next milestone.")
        return 0
    except (UpstoxHistoricalDataError, RuntimeError, ValueError, OSError) as exc:
        print(f"Historical check failed: {exc}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
