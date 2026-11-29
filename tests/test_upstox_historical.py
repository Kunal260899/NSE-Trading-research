from datetime import date, datetime, timezone

import pytest

from trading_assistant.providers.upstox.historical import (
    UpstoxHistoricalDataClient,
    UpstoxHistoricalDataError,
    timeframe_seconds,
)


class FakeResponse:
    def __init__(self, payload, *, status_code=200, text=None):
        self.payload = payload
        self.status_code = status_code
        self.ok = 200 <= status_code < 400
        self.text = text if text is not None else ""

    def json(self):
        return self.payload


class FakeSession:
    def __init__(self, response):
        self.response = response
        self.calls = []

    def get(self, url, *, headers, timeout):
        self.calls.append((url, headers, timeout))
        return self.response


def test_timeframe_seconds_validates_supported_intervals():
    assert timeframe_seconds("minutes", 5) == 300
    assert timeframe_seconds("hours", 1) == 3600
    assert timeframe_seconds("days", 1) == 86400
    with pytest.raises(ValueError):
        timeframe_seconds("minutes", 301)


def test_fetch_builds_candles_and_sorts_oldest_first():
    session = FakeSession(
        FakeResponse(
            {
                "status": "success",
                "data": {
                    "candles": [
                        ["2026-11-20T09:20:00+05:30", 102, 104, 101, 103, 2000, 0],
                        ["2026-11-20T09:15:00+05:30", 100, 103, 99, 102, 1500, 0],
                    ]
                },
            }
        )
    )
    client = UpstoxHistoricalDataClient("safe-token", session=session)
    candles = client.get_candles(
        "NSE_EQ|INE002A01018",
        unit="minutes",
        interval=5,
        from_date=date(2026, 11, 20),
        to_date=date(2026, 11, 20),
        symbol="RELIANCE",
    )

    assert len(candles) == 2
    assert candles[0].close == 102
    assert candles[0].timeframe_seconds == 300
    assert candles[0].start_time.tzinfo == timezone.utc
    assert candles[0].start_time == datetime(2026, 11, 20, 3, 45, tzinfo=timezone.utc)
    assert candles[0].provider == "upstox_historical"
    assert "%7C" in session.calls[0][0]
    assert session.calls[0][1]["Authorization"] == "Bearer safe-token"


def test_fetch_rejects_bad_http_response_without_returning_data():
    session = FakeSession(FakeResponse({}, status_code=401, text="unauthorized"))
    client = UpstoxHistoricalDataClient("safe-token", session=session)
    with pytest.raises(UpstoxHistoricalDataError, match="HTTP 401"):
        client.get_candles(
            "NSE_EQ|INE002A01018",
            unit="minutes",
            interval=1,
            from_date=date(2026, 11, 20),
            to_date=date(2026, 11, 20),
            symbol="RELIANCE",
        )


def test_fetch_rejects_naive_timestamps_and_bad_ohlcv():
    payloads = [
        {"data": {"candles": [["2026-11-20T09:15:00", 100, 103, 99, 102, 1500, 0]]}},
        {"data": {"candles": [["2026-11-20T09:15:00+05:30", 100, 98, 99, 102, 1500, 0]]}},
    ]
    for payload in payloads:
        client = UpstoxHistoricalDataClient(
            "safe-token", session=FakeSession(FakeResponse(payload))
        )
        with pytest.raises(UpstoxHistoricalDataError):
            client.get_candles(
                "NSE_EQ|INE002A01018",
                unit="minutes",
                interval=1,
                from_date=date(2026, 11, 20),
                to_date=date(2026, 11, 20),
                symbol="RELIANCE",
            )


def test_fetch_rejects_duplicate_timestamps():
    row = ["2026-11-20T09:15:00+05:30", 100, 103, 99, 102, 1500, 0]
    client = UpstoxHistoricalDataClient(
        "safe-token",
        session=FakeSession(FakeResponse({"data": {"candles": [row, row]}})),
    )
    with pytest.raises(UpstoxHistoricalDataError, match="duplicate"):
        client.get_candles(
            "NSE_EQ|INE002A01018",
            unit="minutes",
            interval=1,
            from_date=date(2026, 11, 20),
            to_date=date(2026, 11, 20),
            symbol="RELIANCE",
        )
