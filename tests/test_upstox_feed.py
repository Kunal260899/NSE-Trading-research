from datetime import datetime, timezone

from trading_assistant.providers.instrument_mapping import ProviderInstrument
from trading_assistant.providers.upstox.feed import parse_feed_response


class FakeLTPC:
    def __init__(self, ltp, ltt, ltq):
        self.ltp = ltp
        self.ltt = ltt
        self.ltq = ltq


class FakeMarketFull:
    def __init__(self, ltpc, vtt):
        self.ltpc = ltpc
        self.vtt = vtt


class FakeFullFeed:
    def __init__(self, market):
        self.marketFF = market

    def WhichOneof(self, name):
        return "marketFF" if name == "FullFeedUnion" else None


class FakeFeed:
    def __init__(self, full_feed):
        self.fullFeed = full_feed

    def WhichOneof(self, name):
        return "fullFeed" if name == "FeedUnion" else None


class FakeResponse:
    def __init__(self, feeds, current_ts):
        self.feeds = feeds
        self.currentTs = current_ts


def test_parse_full_feed_to_normalized_market_tick():
    instrument = ProviderInstrument(
        provider="upstox",
        symbol="RELIANCE",
        exchange="NSE",
        instrument_id="NSE_EQ|INE002A01018",
        trading_symbol="RELIANCE",
        segment="NSE_EQ",
    )
    ltt_ms = 1_800_000_000_123
    response = FakeResponse(
        {
            instrument.instrument_id: FakeFeed(
                FakeFullFeed(FakeMarketFull(FakeLTPC(1500.25, ltt_ms, 12), 987654))
            ),
            "NSE_EQ|UNKNOWN": FakeFeed(
                FakeFullFeed(FakeMarketFull(FakeLTPC(10, ltt_ms, 1), 20))
            ),
        },
        current_ts=ltt_ms + 20,
    )
    received = datetime(2026, 11, 14, 8, 0, tzinfo=timezone.utc)

    ticks = parse_feed_response(
        response, {instrument.instrument_id: instrument}, received_at=received
    )

    assert len(ticks) == 1
    assert ticks[0].symbol == "RELIANCE"
    assert ticks[0].last_price == 1500.25
    assert ticks[0].cumulative_volume == 987654
    assert ticks[0].timestamp == datetime.fromtimestamp(ltt_ms / 1000, tz=timezone.utc)
    assert ticks[0].received_at == received
    assert ticks[0].provider == "upstox"
