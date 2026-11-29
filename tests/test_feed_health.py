from datetime import timedelta

from trading_assistant.streaming.feed_health import FeedHealthMonitor


def test_feed_becomes_stale_when_disconnected(base_time):
    monitor = FeedHealthMonitor("test", stale_after_seconds=5)
    monitor.set_connected(False)
    assert monitor.snapshot(now=base_time).stale is True


def test_feed_freshness_uses_receive_time(base_time):
    monitor = FeedHealthMonitor("test", stale_after_seconds=5)
    monitor.set_connected(True)
    monitor.record_event(base_time, base_time)
    assert monitor.snapshot(now=base_time + timedelta(seconds=2)).stale is False
    assert monitor.snapshot(now=base_time + timedelta(seconds=8)).stale is True
