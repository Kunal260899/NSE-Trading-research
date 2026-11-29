from __future__ import annotations

import re
from collections import defaultdict
from statistics import mean, median
from typing import Iterable

from trading_assistant.backtesting.models import TradeResult, is_data_end_mark
from trading_assistant.market.timezones import INDIA_TZ

_RSI_RE = re.compile(r"RSI (?:recovery )?momentum\s+([0-9]+(?:\.[0-9]+)?)", re.IGNORECASE)
_REL_VOL_RE = re.compile(
    r"(?:Daily\s+)?Relative volume\s+([0-9]+(?:\.[0-9]+)?)x", re.IGNORECASE
)


def _extract_number(pattern: re.Pattern[str], reasons: Iterable[str]) -> float | None:
    for reason in reasons:
        match = pattern.search(reason)
        if match:
            try:
                return float(match.group(1))
            except ValueError:
                return None
    return None


def _bucket(value: float, edges: tuple[float, ...], labels: tuple[str, ...]) -> str:
    for edge, label in zip(edges, labels):
        if value < edge:
            return label
    return labels[-1]


def build_trade_diagnostics(trades: Iterable[TradeResult]) -> list[dict[str, object]]:
    """Build descriptive, feature-bucketed trade statistics from simulated candidates.

    The input is normally the independently simulated qualified candidate pool,
    not the sequentially selected portfolio. These breakdowns are exploratory
    and must not be treated as independent out-of-sample evidence.
    """
    groups: dict[tuple[str, str], list[TradeResult]] = defaultdict(list)
    completed = [trade for trade in trades if not is_data_end_mark(trade.exit_reason)]

    for trade in completed:
        candidate = trade.candidate
        local_entry = candidate.entry_time.astimezone(INDIA_TZ)
        groups[("strategy", candidate.strategy)].append(trade)
        groups[("setup_variant", candidate.setup_variant)].append(trade)
        groups[("market_regime", candidate.regime)].append(trade)
        groups[("entry_hour_ist", f"{local_entry.hour:02d}:00-{local_entry.hour:02d}:59")].append(trade)
        groups[("score_band", _bucket(
            candidate.score, (80, 90, 96, 100), ("<80", "80-89.99", "90-95.99", "96-99.99", "100")
        ) if candidate.score < 100 else "100")].append(trade)
        groups[("exit_reason", trade.exit_reason)].append(trade)
        groups[("exit_policy", trade.exit_policy)].append(trade)

        feats = candidate.features
        rsi_value = feats.get("rsi") if feats.get("rsi") is not None else _extract_number(_RSI_RE, candidate.reasons)
        if rsi_value is not None:
            rsi_label = _bucket(
                rsi_value, (50, 55, 60, 65, 70), ("<50", "50-54.99", "55-59.99", "60-64.99", "65-69.99", "70+")
            )
            groups[("rsi_band", rsi_label)].append(trade)

        relative_volume = (
            feats.get("rel_volume") if feats.get("rel_volume") is not None
            else _extract_number(_REL_VOL_RE, candidate.reasons)
        )
        for name, edges, labels in (
            ("pullback_depth_atr", (0.0, 0.25, 0.5), ("<0 (above EMA20)", "0-0.25", "0.25-0.5", "0.5+")),
            ("recovery_extension_atr", (0.1, 0.25, 0.5), ("<0.1", "0.1-0.25", "0.25-0.5", "0.5+")),
            ("minutes_from_open", (30, 90, 240), ("first 30m", "30-90m", "90-240m", "last 2h")),
            ("ema20_extension_atr", (0.5, 1.0, 1.5), ("<0.5", "0.5-1.0", "1.0-1.5", "1.5+")),
            ("atr_pct", (0.2, 0.4, 0.8), ("<0.2%", "0.2-0.4%", "0.4-0.8%", "0.8%+")),
        ):
            value = feats.get(name)
            if value is not None and value == value:
                groups[(name, _bucket(value, edges, labels))].append(trade)
        if relative_volume is not None:
            volume_label = _bucket(
                relative_volume, (1.5, 2, 3, 5), ("<1.5x", "1.5-1.99x", "2-2.99x", "3-4.99x", "5x+")
            )
            groups[("relative_volume_band", volume_label)].append(trade)

    rows: list[dict[str, object]] = []
    for (dimension, bucket), rows_in_group in sorted(groups.items()):
        returns = [trade.net_return_pct for trade in rows_in_group]
        wins = sum(value > 0 for value in returns)
        positive = sum(value for value in returns if value > 0)
        negative = abs(sum(value for value in returns if value < 0))
        benchmark = [
            trade.benchmark_return_pct for trade in rows_in_group
            if trade.benchmark_return_pct is not None
        ]
        net_rr = [
            trade.expected_net_reward_risk for trade in rows_in_group
            if trade.expected_net_reward_risk is not None
        ]
        rows.append({
            "dimension": dimension,
            "bucket": bucket,
            "trades": len(rows_in_group),
            "wins": wins,
            "losses": sum(value < 0 for value in returns),
            "win_rate_pct": wins / len(returns) * 100.0 if returns else 0.0,
            "average_net_return_pct": mean(returns) if returns else 0.0,
            "median_net_return_pct": median(returns) if returns else 0.0,
            "profit_factor": positive / negative if negative else ("inf" if positive else ""),
            "average_score": mean(trade.candidate.score for trade in rows_in_group),
            "average_expected_net_reward_risk": mean(net_rr) if net_rr else "",
            "average_benchmark_return_pct": mean(benchmark) if benchmark else "",
        })
    return rows
