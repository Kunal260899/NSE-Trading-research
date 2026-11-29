from __future__ import annotations

import csv
from datetime import datetime, timedelta
from pathlib import Path
from collections.abc import Iterable

from trading_assistant.market.models import Candle

CANDLE_FIELDS = [
    "timestamp_utc", "symbol", "exchange", "timeframe_seconds",
    "open", "high", "low", "close", "volume",
]


def save_candles_csv(path: str | Path, candles: Iterable[Candle]) -> Path:
    destination = Path(path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    ordered = sorted(candles, key=lambda candle: candle.start_time)
    with destination.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=CANDLE_FIELDS)
        writer.writeheader()
        for candle in ordered:
            writer.writerow({
                "timestamp_utc": candle.start_time.isoformat(),
                "symbol": candle.symbol,
                "exchange": candle.exchange,
                "timeframe_seconds": candle.timeframe_seconds,
                "open": candle.open,
                "high": candle.high,
                "low": candle.low,
                "close": candle.close,
                "volume": candle.volume,
            })
    return destination


def load_candles_csv(path: str | Path) -> tuple[Candle, ...]:
    source = Path(path)
    candles: list[Candle] = []
    with source.open("r", newline="", encoding="utf-8-sig") as stream:
        reader = csv.DictReader(stream)
        missing = set(CANDLE_FIELDS) - set(reader.fieldnames or ())
        if missing:
            raise ValueError(f"{source} is missing candle columns: {sorted(missing)}")
        for row_number, row in enumerate(reader, start=2):
            try:
                start = datetime.fromisoformat(row["timestamp_utc"])
                if start.tzinfo is None or start.utcoffset() is None:
                    raise ValueError("timestamp must include timezone")
                seconds = int(row["timeframe_seconds"])
                candles.append(Candle(
                    symbol=row["symbol"], exchange=row["exchange"],
                    timeframe_seconds=seconds, start_time=start,
                    end_time=start + timedelta(seconds=seconds),
                    open=float(row["open"]), high=float(row["high"]),
                    low=float(row["low"]), close=float(row["close"]),
                    volume=int(float(row["volume"])), tick_count=0,
                    provider="historical_csv",
                ))
            except (KeyError, TypeError, ValueError) as exc:
                raise ValueError(f"{source}:{row_number}: invalid candle row: {exc}") from exc
    candles.sort(key=lambda candle: candle.start_time)
    deduplicated: dict[datetime, Candle] = {}
    for candle in candles:
        deduplicated[candle.start_time] = candle
    return tuple(deduplicated[key] for key in sorted(deduplicated))


def load_candle_directory(
    directory: str | Path, *, suffix: str = "*.csv",
) -> dict[str, tuple[Candle, ...]]:
    root = Path(directory)
    if not root.exists():
        return {}
    grouped: dict[str, dict[datetime, Candle]] = {}
    for path in sorted(root.glob(suffix)):
        for candle in load_candles_csv(path):
            grouped.setdefault(candle.symbol, {})[candle.start_time] = candle
    return {
        symbol: tuple(by_time[key] for key in sorted(by_time))
        for symbol, by_time in grouped.items()
    }
