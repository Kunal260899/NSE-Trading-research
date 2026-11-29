from __future__ import annotations

from collections import defaultdict

from trading_assistant.market.models import MarketTick


class VolumeDeltaTracker:
    """Convert cumulative session volume to non-negative per-event deltas."""

    def __init__(self) -> None:
        self._last_cumulative: dict[tuple[str, str], int] = {}

    def get_delta(self, tick: MarketTick) -> int:
        key = (tick.exchange, tick.symbol)

        if tick.cumulative_volume is not None:
            current = tick.cumulative_volume
            previous = self._last_cumulative.get(key)
            self._last_cumulative[key] = current
            if previous is None or current < previous:
                # First observation or provider/session counter reset. Do not
                # invent volume for the first observation or a reset.
                return 0
            return current - previous

        return tick.volume_delta or 0

    def reset(self, symbol: str | None = None, exchange: str | None = None) -> None:
        if symbol is None and exchange is None:
            self._last_cumulative.clear()
            return
        for key in list(self._last_cumulative):
            key_exchange, key_symbol = key
            if (symbol is None or symbol == key_symbol) and (
                exchange is None or exchange == key_exchange
            ):
                del self._last_cumulative[key]
