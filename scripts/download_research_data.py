from __future__ import annotations

import argparse
import os
import sys
import time
import requests
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from trading_assistant.market.universe import load_nifty200  # noqa: E402
from trading_assistant.providers.upstox.auth import load_env_file  # noqa: E402
from trading_assistant.providers.upstox.historical import (  # noqa: E402
    UpstoxHistoricalDataClient,
    UpstoxHistoricalDataError,
)
from trading_assistant.providers.upstox.instruments import UpstoxInstrumentMapper  # noqa: E402
from trading_assistant.providers.upstox.chunking import (  # noqa: E402
    UPSTOX_INTRADAY_HISTORY_START, is_chunk_final, split_date_range,
)
from trading_assistant.storage.candle_csv import save_candles_csv  # noqa: E402


def _fetch_with_retry(client, instrument, *, unit, interval, start, end, symbol):
    for attempt in range(4):
        try:
            return client.get_candles(
                instrument, unit=unit, interval=interval,
                from_date=start, to_date=end, symbol=symbol,
            )
        except UpstoxHistoricalDataError as exc:
            message = str(exc)
            retryable = "HTTP 429" in message or "timed out" in message.lower()
            if not retryable or attempt == 3:
                raise
            time.sleep(min(2 ** attempt * 2, 20))
    return ()


def _download_one(client, *, instrument_key, symbol, unit, interval, start, end,
                  directory, overwrite, delay):
    """Download start..end in Upstox-safe calendar chunks; completed chunks are cached."""
    folder = PROJECT_ROOT / "data" / "historical" / directory
    folder.mkdir(parents=True, exist_ok=True)
    today = datetime.now(ZoneInfo("Asia/Kolkata")).date()
    status, total = "cached", 0
    for chunk_start, chunk_end in split_date_range(start, end, unit, interval):
        destination = folder / f"{symbol}_{unit}_{interval}_{chunk_start}_{chunk_end}.csv"
        if destination.exists() and not overwrite and is_chunk_final(chunk_end, today):
            continue
        candles = _fetch_with_retry(
            client, instrument_key, unit=unit, interval=interval,
            start=chunk_start, end=chunk_end, symbol=symbol,
        )
        if candles:
            save_candles_csv(destination, candles)
            total += len(candles)
            status = "downloaded"
        elif status == "cached":
            status = "empty"
        time.sleep(max(0.0, delay))
    print(f"  {status.upper():<10} {symbol:<14} {unit}/{interval:<3} {total:>7} candles")
    return status, total


def _search_index_key(access_token: str, query: str, wanted_alias: str) -> str | None:
    """Resolve a benchmark via Upstox Instrument Search if the BOD master lacks it."""
    url = "https://api.upstox.com/v2/instruments/search"
    try:
        response = requests.get(
            url,
            headers={"Accept": "application/json", "Authorization": f"Bearer {access_token}"},
            params={"query": query, "exchanges": "NSE", "segments": "INDEX", "page_number": 1, "records": 30},
            timeout=20,
        )
    except requests.RequestException as exc:
        raise RuntimeError(f"Upstox index search request failed for {query}: {exc}") from exc
    if not response.ok:
        raise RuntimeError(f"Upstox index search failed for {query}: HTTP {response.status_code} {response.text[:300]}")
    payload = response.json()
    matches = []
    wanted = "".join(ch for ch in wanted_alias.upper() if ch.isalnum())
    for row in payload.get("data", []) if isinstance(payload, dict) else []:
        if not isinstance(row, dict):
            continue
        if row.get("exchange") != "NSE" or row.get("segment") != "NSE_INDEX" or row.get("instrument_type") != "INDEX":
            continue
        aliases = [str(row.get(field) or "") for field in ("name", "trading_symbol", "short_name")]
        compact = ["".join(ch for ch in alias.upper() if ch.isalnum()) for alias in aliases]
        if wanted in compact:
            key = str(row.get("instrument_key") or "").strip()
            if key:
                matches.append(key)
    return matches[0] if len(set(matches)) == 1 else None

def main() -> int:
    parser = argparse.ArgumentParser(
        description="Bulk-download historical OHLCV for Nifty 200 and benchmarks (read-only)."
    )
    parser.add_argument("--timeframes", default="all", help="Comma list: daily,intraday,hourly or all")
    parser.add_argument("--to-date", help="Last date to request (YYYY-MM-DD); defaults to today India")
    parser.add_argument("--daily-days", type=int, default=730, help="Daily calendar-day lookback (default 730)")
    parser.add_argument("--intraday-days", type=int, default=30, help="1m/5m lookback in calendar days (chunked per month; Upstox history starts Jan 2022)")
    parser.add_argument("--hourly-days", type=int, default=85, help="60m lookback in calendar days (chunked per quarter; history starts Jan 2022)")
    parser.add_argument("--symbols", help="Optional comma-separated equity symbols; defaults to all enabled Nifty 200")
    parser.add_argument("--limit", type=int, help="Download only the first N symbols (smoke test)")
    parser.add_argument("--delay", type=float, default=0.20, help="Delay between successful API calls in seconds")
    parser.add_argument("--overwrite", action="store_true", help="Replace matching cached files")
    args = parser.parse_args()

    selected = {part.strip().lower() for part in args.timeframes.split(",")}
    if selected == {"all"}:
        selected = {"daily", "intraday", "hourly"}
    if not selected <= {"daily", "intraday", "hourly"} or not selected:
        parser.error("--timeframes must be all or a comma list of daily,intraday,hourly")
    if args.daily_days < 201 or args.intraday_days < 1 or args.hourly_days < 1:
        parser.error("daily-days must be >=201; intraday-days and hourly-days must be >=1")
    if args.delay < 0:
        parser.error("delay cannot be negative")

    end = date.fromisoformat(args.to_date) if args.to_date else datetime.now(ZoneInfo("Asia/Kolkata")).date()
    daily_start = end - timedelta(days=args.daily_days)
    intraday_start = end - timedelta(days=args.intraday_days - 1)
    hourly_start = end - timedelta(days=args.hourly_days - 1)
    intraday_start = max(intraday_start, UPSTOX_INTRADAY_HISTORY_START)
    hourly_start = max(hourly_start, UPSTOX_INTRADAY_HISTORY_START)

    load_env_file(PROJECT_ROOT / ".env")
    token = os.getenv("UPSTOX_ACCESS_TOKEN", "").strip()
    if not token:
        print("UPSTOX_ACCESS_TOKEN is missing. Run python scripts/set_upstox_token.py")
        return 2

    try:
        print("Refreshing Upstox NSE instrument master...")
        mapper = UpstoxInstrumentMapper()
        master_count = mapper.refresh()
        constituents = load_nifty200(PROJECT_ROOT / "config" / "nifty200.csv")
        symbols = [item.symbol for item in constituents]
        if args.symbols:
            requested = [item.strip().upper() for item in args.symbols.split(",") if item.strip()]
            missing = sorted(set(requested) - set(symbols))
            if missing:
                raise ValueError(f"Requested symbols are not in config/nifty200.csv: {missing}")
            symbols = requested
        if args.limit is not None:
            if args.limit < 1:
                raise ValueError("--limit must be positive")
            symbols = symbols[:args.limit]

        resolved = mapper.resolve_universe(symbols)
        index_keys = {
            "NIFTY50": mapper.resolve_index("NIFTY 50"),
            "NIFTY200": mapper.resolve_index("NIFTY 200"),
        }
        # The full BOD master is preferred. Search API is a verified fallback,
        # filtered to NSE_INDEX/INDEX and exact normalized aliases.
        for symbol, query, alias in (
            ("NIFTY50", "Nifty 50", "NIFTY50"),
            ("NIFTY200", "Nifty 200", "NIFTY200"),
        ):
            needs_index = (
                "daily" in selected
                or ("intraday" in selected and symbol == "NIFTY200")
                or ("hourly" in selected and symbol == "NIFTY200")
            )
            if index_keys[symbol] is None and needs_index:
                index_keys[symbol] = _search_index_key(token, query, alias)
        required_indices = []
        if "daily" in selected:
            required_indices.extend(name for name in ("NIFTY50", "NIFTY200") if not index_keys[name])
        if "intraday" in selected and not index_keys["NIFTY200"]:
            required_indices.append("NIFTY200 (intraday benchmark)")
        if "hourly" in selected and not index_keys["NIFTY200"]:
            required_indices.append("NIFTY200 (hourly swing benchmark)")
        if required_indices:
            raise ValueError(
                "Could not resolve benchmark index instrument(s) from Upstox's official master: "
                + ", ".join(required_indices)
                + ". Check the latest Upstox NSE instrument master and index availability."
            )
        client = UpstoxHistoricalDataClient(token)
        counts = {"downloaded": 0, "cached": 0, "empty": 0, "candles": 0, "failed": 0}
        print(f"Instrument master: {master_count:,} NSE equities; universe: {len(resolved)} symbols")
        print(f"Date windows: daily {daily_start}..{end}; intraday {intraday_start}..{end}; hourly {hourly_start}..{end}")

        jobs: list[tuple[str, str, int, date, date, str]] = []
        if "daily" in selected:
            for instrument in resolved:
                jobs.append((instrument.instrument_id, instrument.symbol,  "days", 1, daily_start, "daily"))
            for symbol, key in index_keys.items():
                assert key is not None
                jobs.append((key, symbol, "days", 1, daily_start, "daily"))
        if "intraday" in selected:
            for instrument in resolved:
                jobs.append((instrument.instrument_id, instrument.symbol, "minutes", 1, intraday_start, "intraday_1m"))
                jobs.append((instrument.instrument_id, instrument.symbol, "minutes", 5, intraday_start, "intraday_5m"))
            if index_keys["NIFTY200"]:
                jobs.append((index_keys["NIFTY200"], "NIFTY200", "minutes", 5, intraday_start, "intraday_5m"))
        if "hourly" in selected:
            for instrument in resolved:
                jobs.append((instrument.instrument_id, instrument.symbol, "hours", 1, hourly_start, "hourly_60m"))
            if index_keys["NIFTY200"]:
                jobs.append((index_keys["NIFTY200"], "NIFTY200", "hours", 1, hourly_start, "hourly_60m"))

        print(f"\nPlanned requests: {len(jobs)} (cached files will be skipped)")
        for number, (key, symbol, unit, interval, start, folder) in enumerate(jobs, start=1):
            try:
                status, candle_count = _download_one(
                    client, instrument_key=key, symbol=symbol, unit=unit,
                    interval=interval, start=start, end=end, directory=folder,
                    overwrite=args.overwrite, delay=args.delay,
                )
                counts[status] += 1
                counts["candles"] += candle_count
            except (UpstoxHistoricalDataError, OSError, ValueError) as exc:
                counts["failed"] += 1
                print(f"  FAILED {symbol} {unit}/{interval}: {exc}")
            if number % 25 == 0 or number == len(jobs):
                print(f"Progress {number}/{len(jobs)} | downloaded={counts['downloaded']} cached={counts['cached']} failed={counts['failed']}")

        print("\nDownload summary")
        for key, value in counts.items():
            print(f"{key}: {value}")
        print("\nData directories: data/historical/{daily,intraday_1m,intraday_5m,hourly_60m}")
        return 1 if counts["failed"] else 0
    except (RuntimeError, ValueError, OSError) as exc:
        print(f"Bulk download failed: {exc}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
