"""Pre-trade risk controls, data-quality checks and the persistent kill switch."""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, time

from trading_assistant.live.state_store import StateStore
from trading_assistant.market.models import Candle
from trading_assistant.market.timezones import INDIA_TZ


@dataclass(frozen=True)
class RiskConfig:
    earliest_entry: time = time(9, 30)
    entry_cutoff: time = time(14, 30)
    max_trades_per_day: int = 3
    max_daily_loss_pct: float = 2.0        # of starting-of-day equity; breach => stand down for the day
    max_consecutive_losses: int = 3        # stand down for the day
    max_price_jump_pct: float = 15.0       # candle-to-candle; NSE circuit bands are far tighter


@dataclass
class Decision:
    allowed: bool
    reasons: list[str] = field(default_factory=list)


class RiskGuard:
    def __init__(self, store: StateStore, config: RiskConfig | None = None,
                 feed_is_stale: Callable[[], bool] = lambda: False,
                 research_gate_allows_buy_alerts: bool = False) -> None:
        self.store, self.config = store, config or RiskConfig()
        self.feed_is_stale = feed_is_stale
        self.gate_open = research_gate_allows_buy_alerts

    # kill switch (persists across restarts; clear it deliberately) -------
    def trip_kill_switch(self, reason: str) -> None:
        self.store.set("kill_switch", {"on": True, "reason": reason})

    def clear_kill_switch(self) -> None:
        self.store.set("kill_switch", {"on": False, "reason": ""})

    @property
    def kill_switch(self) -> dict:
        return self.store.get("kill_switch", {"on": False, "reason": ""})

    def check_entry(self, *, now: datetime, equity_start_of_day: float, trades_today: list[dict]) -> Decision:
        c, why = self.config, []
        if self.kill_switch["on"]:
            why.append(f"kill switch: {self.kill_switch['reason']}")
        local = now.astimezone(INDIA_TZ).time().replace(tzinfo=None)
        if not c.earliest_entry <= local < c.entry_cutoff:
            why.append(f"outside entry window {c.earliest_entry}-{c.entry_cutoff}")
        if self.feed_is_stale():
            why.append("market-data feed stale")
        if len(trades_today) >= c.max_trades_per_day:
            why.append(f"max trades per day ({c.max_trades_per_day}) reached")
        pnl = sum(t["net_pnl"] for t in trades_today)
        if equity_start_of_day > 0 and pnl <= -equity_start_of_day * c.max_daily_loss_pct / 100.0:
            why.append(f"daily loss limit {c.max_daily_loss_pct}% reached")
        streak = 0
        for t in reversed(trades_today):
            if t["net_pnl"] < 0:
                streak += 1
            else:
                break
        if streak >= c.max_consecutive_losses:
            why.append(f"{streak} consecutive losses today")
        return Decision(not why, why)


class DataQualityMonitor:
    """Rejects obviously bad candles before they reach the strategy."""

    def __init__(self, max_jump_pct: float = 15.0) -> None:
        self.max_jump_pct = max_jump_pct
        self._last_close: dict[tuple[str, int], float] = {}
        self.rejected: list[tuple[str, str]] = []

    def accept(self, candle: Candle) -> bool:
        problem = None
        if min(candle.open, candle.high, candle.low, candle.close) <= 0:
            problem = "non-positive price"
        elif not (candle.low <= min(candle.open, candle.close) and candle.high >= max(candle.open, candle.close)):
            problem = "inconsistent OHLC"
        elif candle.volume < 0:
            problem = "negative volume"
        else:
            key = (candle.symbol, candle.timeframe_seconds)
            prev = self._last_close.get(key)
            if prev and abs(candle.open / prev - 1.0) * 100.0 > self.max_jump_pct:
                problem = f"gap {abs(candle.open / prev - 1) * 100:.1f}% vs previous close"
        if problem:
            self.rejected.append((candle.symbol, problem))
            return False
        self._last_close[(candle.symbol, candle.timeframe_seconds)] = candle.close
        return True
