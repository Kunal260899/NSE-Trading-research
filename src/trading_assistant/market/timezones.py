"""Timezone helpers for market timestamps.

All market data is kept timezone-aware and normalized to UTC internally.
User-facing timestamps are rendered in India Standard Time (Asia/Kolkata).
"""
from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo

INDIA_TZ = ZoneInfo("Asia/Kolkata")


def to_ist(value: datetime) -> datetime:
    """Convert an aware datetime to IST without changing the instant."""
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("timestamp must be timezone-aware")
    return value.astimezone(INDIA_TZ)


def format_ist(value: datetime) -> str:
    """Return an ISO-8601 timestamp with the +05:30 IST offset."""
    return to_ist(value).isoformat()
