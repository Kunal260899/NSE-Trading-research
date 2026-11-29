from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime, timezone
from typing import Any

from trading_assistant.market.models import MarketTick
from trading_assistant.providers.instrument_mapping import ProviderInstrument


def _oneof(message: Any, group_name: str) -> str | None:
    which_oneof = getattr(message, "WhichOneof", None)
    if callable(which_oneof):
        return which_oneof(group_name)
    return None


def _extract_ltpc(feed: Any) -> tuple[Any | None, int | None]:
    """Return (LTPC message, cumulative session volume) from a V3 Feed item."""
    union = _oneof(feed, "FeedUnion")
    if union == "ltpc":
        return feed.ltpc, None
    if union != "fullFeed":
        return None, None

    full_feed = feed.fullFeed
    full_union = _oneof(full_feed, "FullFeedUnion")
    if full_union == "marketFF":
        market_full = full_feed.marketFF
        return market_full.ltpc, int(getattr(market_full, "vtt", 0))
    if full_union == "indexFF":
        return full_feed.indexFF.ltpc, None
    return None, None


def parse_feed_response(
    response: Any,
    instruments_by_key: Mapping[str, ProviderInstrument],
    *,
    received_at: datetime | None = None,
) -> tuple[MarketTick, ...]:
    """Convert a decoded Upstox Market Data Feed V3 message into normalized ticks.

    The V3 feed reports the last-traded-price state, not a guaranteed tape of
    every exchange execution. ``vtt`` is cumulative session volume, so it is
    passed through as cumulative volume and de-duplicated by the core pipeline.
    """
    received_at = received_at or datetime.now(timezone.utc)
    if received_at.tzinfo is None or received_at.utcoffset() is None:
        raise ValueError("received_at must be timezone-aware")

    ticks: list[MarketTick] = []
    feeds = getattr(response, "feeds", {})
    response_timestamp_ms = int(getattr(response, "currentTs", 0) or 0)

    for instrument_key, feed in feeds.items():
        instrument = instruments_by_key.get(instrument_key)
        if instrument is None:
            continue

        ltpc, cumulative_volume = _extract_ltpc(feed)
        if ltpc is None:
            continue

        last_price = float(getattr(ltpc, "ltp", 0.0) or 0.0)
        if last_price <= 0:
            continue

        event_timestamp_ms = int(getattr(ltpc, "ltt", 0) or response_timestamp_ms)
        if event_timestamp_ms <= 0:
            continue
        timestamp = datetime.fromtimestamp(event_timestamp_ms / 1000, tz=timezone.utc)
        last_trade_quantity = int(getattr(ltpc, "ltq", 0) or 0)
        volume_marker = "" if cumulative_volume is None else str(cumulative_volume)
        event_id = (
            f"{event_timestamp_ms}:{last_price:.8f}:"
            f"{last_trade_quantity}:{volume_marker}"
        )

        ticks.append(
            MarketTick(
                symbol=instrument.symbol,
                exchange=instrument.exchange,
                timestamp=timestamp,
                received_at=received_at,
                last_price=last_price,
                cumulative_volume=cumulative_volume,
                event_id=event_id,
                provider="upstox",
            )
        )

    return tuple(ticks)
