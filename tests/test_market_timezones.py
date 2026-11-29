from datetime import datetime, timezone

import pytest

from trading_assistant.market.timezones import format_ist, to_ist


def test_utc_timestamp_formats_as_ist_with_explicit_offset():
    stamp = datetime(2026, 10, 30, 4, 0, tzinfo=timezone.utc)
    assert format_ist(stamp) == "2026-10-30T09:30:00+05:30"
    assert to_ist(stamp).hour == 9


def test_naive_timestamp_is_rejected():
    with pytest.raises(ValueError, match="timezone-aware"):
        format_ist(datetime(2026, 10, 30, 4, 0))
