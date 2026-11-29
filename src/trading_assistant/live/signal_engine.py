"""Run the SAME pullback generator used in backtests on a rolling window of completed candles.

Parity trick: a signal's entry is "the open of the next 1-minute bar", which does not exist yet
in live trading. When a 1-minute candle completes we append a zero-volume placeholder bar that
opens at that candle's close and keep only candidates whose entry_time is the placeholder. All
conditions are therefore evaluated by exactly the backtest code on exactly the completed bars.
"""
from __future__ import annotations

from collections import defaultdict, deque
from collections.abc import Mapping, Sequence
from datetime import timedelta

from trading_assistant.market.models import Candle
from trading_assistant.strategies.intraday_pullback import PullbackParams, generate_intraday_pullback_candidates
from trading_assistant.strategies.models import TradeCandidate


class LiveSignalEngine:
    def __init__(self, params: PullbackParams, nifty50_daily: Sequence[Candle],
                 nifty200_daily: Sequence[Candle], nifty200_5m: Sequence[Candle] = (), *,
                 five_history: int = 800, one_history: int = 1500) -> None:
        self.params = params
        self.nifty50_daily, self.nifty200_daily = tuple(nifty50_daily), tuple(nifty200_daily)
        self.five: dict[str, deque[Candle]] = defaultdict(lambda: deque(maxlen=five_history))
        self.one: dict[str, deque[Candle]] = defaultdict(lambda: deque(maxlen=one_history))
        self._seen: set[tuple[str, object]] = set()
        self._fcache: dict[str, tuple] = {}     # indicator arrays; invalidated on each new 5m bar

    def warm_start(self, five: Mapping[str, Sequence[Candle]], one: Mapping[str, Sequence[Candle]]) -> None:
        for symbol, candles in five.items():
            self.five[symbol].extend(sorted(candles, key=lambda c: c.start_time))
        for symbol, candles in one.items():
            self.one[symbol].extend(sorted(candles, key=lambda c: c.start_time))

    def set_daily(self, nifty50: Sequence[Candle], nifty200: Sequence[Candle]) -> None:
        self.nifty50_daily, self.nifty200_daily = tuple(nifty50), tuple(nifty200)

    @staticmethod
    def _append(queue: deque[Candle], candle: Candle) -> bool:
        if queue and candle.start_time <= queue[-1].start_time:
            return False                       # duplicate / out-of-order completed candle
        queue.append(candle)
        return True

    def on_candle(self, candle: Candle) -> list[TradeCandidate]:
        """Feed one completed candle (5m or 1m). Returns new actionable candidates (0..n)."""
        if candle.timeframe_seconds == 300:
            if self._append(self.five[candle.symbol], candle):
                self._fcache.pop(candle.symbol, None)
            return []
        if candle.timeframe_seconds != 60:
            return []
        if not self._append(self.one[candle.symbol], candle):
            return []
        five = self.five.get(candle.symbol)
        if not five or len(five) < 55:
            return []
        gap = (candle.start_time - five[-1].end_time).total_seconds()
        if not 0 <= gap < self.params.confirmation_window_minutes * 60:
            return []                          # no 5-minute signal bar can still be confirming
        placeholder = Candle(
            candle.symbol, candle.exchange, 60, candle.end_time, candle.end_time + timedelta(minutes=1),
            candle.close, candle.close, candle.close, candle.close, 0, 0, "live_placeholder")
        ones = list(self.one[candle.symbol]) + [placeholder]
        found = generate_intraday_pullback_candidates(
            {candle.symbol: list(five)}, {candle.symbol: ones}, self.nifty50_daily, self.nifty200_daily,
            params=self.params, feature_cache=self._fcache, scan_last_bars=40)
        fresh = []
        for c in found:
            if c.entry_time != placeholder.start_time:
                continue
            key = (c.symbol, c.signal_time)
            if key in self._seen:
                continue
            self._seen.add(key)
            fresh.append(c)
        return fresh
