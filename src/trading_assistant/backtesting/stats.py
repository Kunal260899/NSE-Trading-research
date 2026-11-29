"""Small-sample-honest statistics for trade results (R-multiples, cluster bootstrap)."""
from __future__ import annotations

import random
from collections import defaultdict
from collections.abc import Callable, Sequence
from math import sqrt
from statistics import mean, median, pstdev

from trading_assistant.backtesting.models import TradeResult, is_data_end_mark
from trading_assistant.strategies.common import local_date


def completed(trades: Sequence[TradeResult]) -> list[TradeResult]:
    return [t for t in trades if not is_data_end_mark(t.exit_reason) and t.net_r is not None]


def profit_factor(values: Sequence[float]) -> float | None:
    gains = sum(v for v in values if v > 0)
    losses = -sum(v for v in values if v < 0)
    if losses == 0:
        return float("inf") if gains > 0 else None
    return gains / losses


def r_summary(trades: Sequence[TradeResult]) -> dict[str, float | int | None]:
    """Expectancy in R (risk units): comparable across stocks and stop widths."""
    rows = completed(trades)
    r = [t.net_r for t in rows]
    n = len(r)
    if n == 0:
        return {"trades": 0, "mean_r": None, "median_r": None, "win_rate": None,
                "profit_factor_r": None, "total_r": 0.0, "stdev_r": None, "t_stat": None}
    sd = pstdev(r) if n > 1 else 0.0
    return {
        "trades": n, "mean_r": mean(r), "median_r": median(r),
        "win_rate": sum(v > 0 for v in r) / n, "profit_factor_r": profit_factor(r),
        "total_r": sum(r), "stdev_r": sd,
        "t_stat": (mean(r) / (sd / sqrt(n))) if sd > 0 and n > 1 else None,
    }


def cluster_bootstrap(
    trades: Sequence[TradeResult], statistic: Callable[[list[float]], float | None],
    *, resamples: int = 2000, seed: int = 7, confidence: float = 0.90,
) -> tuple[float | None, float | None]:
    """Resample whole *sessions* (trades on one day share market conditions).

    Returns (low, high) percentile interval of `statistic` over R-multiples.
    """
    rows = completed(trades)
    by_day: dict[object, list[float]] = defaultdict(list)
    for t in rows:
        by_day[local_date(t.candidate.entry_time)].append(t.net_r)
    days = list(by_day.values())
    if len(days) < 3:
        return None, None
    rng = random.Random(seed)
    draws: list[float] = []
    for _ in range(resamples):
        sample: list[float] = []
        for _ in days:
            sample.extend(rng.choice(days))
        value = statistic(sample)
        if value is not None and value == value and value != float("inf"):
            draws.append(value)
    if not draws:
        return None, None
    draws.sort()
    alpha = (1 - confidence) / 2
    return draws[int(alpha * (len(draws) - 1))], draws[int((1 - alpha) * (len(draws) - 1))]


def robust_score(trades: Sequence[TradeResult], *, min_trades: int = 30, z: float = 1.0) -> float:
    """Selection objective: mean R minus z standard errors; -inf when too few trades."""
    s = r_summary(trades)
    if s["trades"] is None or s["trades"] < min_trades or s["stdev_r"] is None:
        return float("-inf")
    return s["mean_r"] - z * s["stdev_r"] / sqrt(s["trades"])


def group_summary(trades: Sequence[TradeResult], key: Callable[[TradeResult], object]) -> list[dict]:
    """Per-group trades / win rate / mean % / mean R / profit factor (e.g. by year or regime)."""
    groups: dict[object, list[TradeResult]] = defaultdict(list)
    for t in completed(trades):
        groups[key(t)].append(t)
    rows = []
    for label in sorted(groups, key=str):
        rows_g = groups[label]
        pct = [t.net_return_pct for t in rows_g]
        r = [t.net_r for t in rows_g]
        rows.append({"group": label, "trades": len(rows_g), "win_rate": sum(v > 0 for v in pct) / len(pct),
                     "mean_return_pct": mean(pct), "mean_r": mean(r), "profit_factor_pct": profit_factor(pct),
                     "sum_return_pct": sum(pct)})
    return rows
