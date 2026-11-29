"""Point-in-time index membership to reduce survivorship bias.

Today's Nifty 200 list over-represents stocks that rose enough to enter and omits ones that
fell out. Provide a CSV of historical membership spans (build it from NSE's index
reconstitution circulars) and signals from symbols that were not members on the signal
date are dropped. CSV columns: symbol,from_date,to_date  (to_date blank = still a member).
"""
from __future__ import annotations

import csv
from collections import defaultdict
from datetime import date
from pathlib import Path

from trading_assistant.strategies.common import local_date
from trading_assistant.strategies.models import TradeCandidate


class PointInTimeUniverse:
    def __init__(self, spans: dict[str, list[tuple[date, date | None]]]) -> None:
        self._spans = spans

    @classmethod
    def from_csv(cls, path: str | Path) -> "PointInTimeUniverse":
        spans: dict[str, list[tuple[date, date | None]]] = defaultdict(list)
        with Path(path).open(newline="", encoding="utf-8") as fh:
            for row in csv.DictReader(fh):
                start = date.fromisoformat(row["from_date"].strip())
                end = date.fromisoformat(row["to_date"].strip()) if row.get("to_date", "").strip() else None
                if end is not None and end < start:
                    raise ValueError(f"membership span ends before it starts: {row}")
                spans[row["symbol"].strip().upper()].append((start, end))
        return cls(dict(spans))

    def is_member(self, symbol: str, day: date) -> bool:
        return any(a <= day and (b is None or day <= b) for a, b in self._spans.get(symbol.upper(), ()))

    def candidate_filter(self):
        return lambda c: self.is_member(c.symbol, local_date(c.signal_time))

    def coverage_report(self, symbols: list[str], first: date, last: date) -> dict:
        unknown = [s for s in symbols if s.upper() not in self._spans]
        return {"symbols_without_membership_data": unknown,
                "share_known": 1 - len(unknown) / max(1, len(symbols)), "window": (first, last)}
