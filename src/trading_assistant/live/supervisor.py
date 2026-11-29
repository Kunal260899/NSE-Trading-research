"""Restart-with-backoff supervision and a feed-staleness watchdog."""
from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable

logger = logging.getLogger(__name__)


async def supervise(run_once: Callable[[], Awaitable[None]], *, name: str, notify: Callable[[str], object],
                    initial_delay: float = 1.0, max_delay: float = 60.0, healthy_after: float = 60.0,
                    max_restarts: int | None = None, sleep=asyncio.sleep, clock=time.monotonic) -> int:
    """Run `run_once` forever; restart on crash with exponential backoff. Returns restart count."""
    delay, restarts = initial_delay, 0
    while True:
        started = clock()
        try:
            await run_once()
            return restarts                       # clean exit (e.g. market closed)
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001
            restarts += 1
            logger.exception("%s crashed", name)
            notify(f"{name} crashed ({type(exc).__name__}); restart #{restarts} in {delay:.0f}s")
            if max_restarts is not None and restarts > max_restarts:
                notify(f"{name}: giving up after {restarts - 1} restarts")
                raise
            if clock() - started >= healthy_after:
                delay = initial_delay            # it ran fine for a while; reset backoff
            await sleep(delay)
            delay = min(delay * 2, max_delay)


class FeedWatchdog:
    """Tracks last-data time; freezes new entries and alerts when the feed goes quiet."""

    def __init__(self, stale_after_seconds: float, notify: Callable[[str], object], clock=time.monotonic) -> None:
        self.stale_after, self._notify, self._clock = stale_after_seconds, notify, clock
        self._last = clock()
        self._alerted = False

    def heartbeat(self) -> None:
        self._last = self._clock()
        if self._alerted:
            self._alerted = False
            self._notify("Feed recovered: data flowing again")

    def is_stale(self) -> bool:
        return self._clock() - self._last > self.stale_after

    def poll(self) -> bool:
        stale = self.is_stale()
        if stale and not self._alerted:
            self._alerted = True
            self._notify(f"FEED STALE: no data for {self._clock() - self._last:.0f}s; new entries frozen")
        return stale
