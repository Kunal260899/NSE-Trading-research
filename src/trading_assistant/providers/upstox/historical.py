from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from urllib.parse import quote
from typing import Any

import requests

from trading_assistant.market.models import Candle

UPSTOX_HISTORICAL_CANDLE_V3_URL = "https://api.upstox.com/v3/historical-candle"


class UpstoxHistoricalDataError(RuntimeError):
    """Raised when Upstox historical candle data cannot be retrieved or parsed."""


def timeframe_seconds(unit: str, interval: int) -> int:
    normalized = unit.strip().lower()
    if normalized == "minutes" and 1 <= interval <= 300:
        return interval * 60
    if normalized == "hours" and 1 <= interval <= 5:
        return interval * 3600
    if normalized == "days" and interval == 1:
        return 86_400
    if normalized == "weeks" and interval == 1:
        return 604_800
    raise ValueError("supported intervals: minutes 1-300, hours 1-5, days 1, weeks 1")


class UpstoxHistoricalDataClient:
    """Read-only client for Upstox Historical Candle Data V3."""

    def __init__(
        self,
        access_token: str,
        *,
        session: requests.Session | Any | None = None,
        base_url: str = UPSTOX_HISTORICAL_CANDLE_V3_URL,
        timeout_seconds: float = 30.0,
    ) -> None:
        if not access_token.strip():
            raise ValueError("Upstox access token cannot be empty")
        if timeout_seconds <= 0:
            raise ValueError("timeout_seconds must be positive")
        self.access_token = access_token.strip()
        self.session = session or requests.Session()
        self.base_url = base_url.rstrip("/")
        self.timeout_seconds = timeout_seconds

    def get_candles(
        self,
        instrument_key: str,
        *,
        unit: str,
        interval: int,
        from_date: date,
        to_date: date,
        symbol: str,
        exchange: str = "NSE",
        url_override: str | None = None,
    ) -> tuple[Candle, ...]:
        """Fetch completed historical candles, returned oldest to newest.

        Upstox path format is:
        /{instrument_key}/{unit}/{interval}/{to_date}/{from_date}
        The response timestamps include their exchange timezone offset.
        """
        key = instrument_key.strip()
        if not key:
            raise ValueError("instrument_key cannot be empty")
        if from_date > to_date:
            raise ValueError("from_date must be on or before to_date")
        seconds = timeframe_seconds(unit, interval)
        normalized_unit = unit.strip().lower()
        encoded_key = quote(key, safe="")
        url = url_override or (
            f"{self.base_url}/{encoded_key}/{normalized_unit}/{interval}/"
            f"{to_date.isoformat()}/{from_date.isoformat()}"
        )
        headers = {
            "Accept": "application/json",
            "Authorization": f"Bearer {self.access_token}",
        }
        try:
            response = self.session.get(
                url, headers=headers, timeout=self.timeout_seconds
            )
        except requests.RequestException as exc:
            raise UpstoxHistoricalDataError(
                f"Upstox historical request failed: {exc}"
            ) from exc

        if not response.ok:
            detail = str(getattr(response, "text", ""))[:700]
            if response.status_code in {401, 403}:
                hint = " Check that UPSTOX_ACCESS_TOKEN is valid and has Historical Data permission."
            elif response.status_code == 429:
                hint = " Upstox rate limit reached; wait before retrying."
            else:
                hint = ""
            raise UpstoxHistoricalDataError(
                f"Upstox historical API returned HTTP {response.status_code}: {detail}.{hint}"
            )

        try:
            payload = response.json()
        except (ValueError, requests.JSONDecodeError) as exc:
            raise UpstoxHistoricalDataError(
                "Upstox historical API returned invalid JSON"
            ) from exc

        candles_payload = (
            payload.get("data", {}).get("candles")
            if isinstance(payload, dict) and isinstance(payload.get("data"), dict)
            else None
        )
        if not isinstance(candles_payload, list):
            raise UpstoxHistoricalDataError(
                "Upstox response did not contain data.candles"
            )

        candles: list[Candle] = []
        for row_number, row in enumerate(candles_payload, start=1):
            if not isinstance(row, (list, tuple)) or len(row) < 6:
                raise UpstoxHistoricalDataError(
                    f"Invalid candle row {row_number}: expected at least 6 values"
                )
            try:
                start = datetime.fromisoformat(str(row[0]))
                if start.tzinfo is None or start.utcoffset() is None:
                    raise ValueError("timestamp has no timezone offset")
                open_price, high, low, close = map(float, row[1:5])
                volume = int(row[5])
            except (TypeError, ValueError, OverflowError) as exc:
                raise UpstoxHistoricalDataError(
                    f"Could not parse historical candle row {row_number}: {exc}"
                ) from exc
            if (
                min(open_price, high, low, close) <= 0
                or high < max(open_price, close)
                or low > min(open_price, close)
                or volume < 0
            ):
                raise UpstoxHistoricalDataError(
                    f"Historical candle row {row_number} contains invalid OHLCV values"
                )

            start_utc = start.astimezone(timezone.utc)
            candles.append(
                Candle(
                    symbol=symbol,
                    exchange=exchange,
                    timeframe_seconds=seconds,
                    start_time=start_utc,
                    end_time=start_utc + timedelta(seconds=seconds),
                    open=open_price,
                    high=high,
                    low=low,
                    close=close,
                    volume=volume,
                    tick_count=0,
                    provider="upstox_historical",
                )
            )

        candles.sort(key=lambda candle: candle.start_time)
        if len({candle.start_time for candle in candles}) != len(candles):
            raise UpstoxHistoricalDataError("Upstox returned duplicate candle timestamps")
        return tuple(candles)

    def get_intraday_candles(
        self, instrument_key: str, *, unit: str, interval: int, symbol: str, exchange: str = "NSE",
    ) -> tuple[Candle, ...]:
        """Today's candles via Upstox Intraday Candle Data V3 (used to warm up a mid-session start).

        The newest row is usually still forming: callers must drop candles whose end_time is in
        the future. Endpoint path follows Upstox's V3 docs; verify against a live call.
        """
        timeframe_seconds(unit, interval)  # validates
        url = f"{self.base_url}/intraday/{quote(instrument_key.strip(), safe='')}/{unit.strip().lower()}/{interval}"
        today = datetime.now(timezone.utc).date()
        return self.get_candles(instrument_key, unit=unit, interval=interval, from_date=today, to_date=today,
                                symbol=symbol, exchange=exchange, url_override=url)

