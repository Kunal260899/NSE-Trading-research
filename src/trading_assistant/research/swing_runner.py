"""Swing research: sensitivity, calendar walk-forward, per-year / per-regime breakdowns.

Same discipline as the intraday runner: signals are causal, so each parameter set is generated
once over the full history and its trades are sliced into train/test windows. Parameters are
chosen on train windows only and scored on the following unseen window.
"""
from __future__ import annotations

from dataclasses import replace
from datetime import date
from typing import Any

from trading_assistant.backtesting.engine import run_strategy_backtests
from trading_assistant.backtesting.stats import cluster_bootstrap, group_summary, r_summary
from trading_assistant.research.walk_forward import make_calendar_folds, param_grid, walk_forward
from trading_assistant.strategies.common import local_date
from trading_assistant.strategies.swing import SwingParams

BOTH = ("bullish", "neutral")

SWING_SENSITIVITY_AXES: dict[str, list] = {
    "stop_mode": ["tighter", "wider"],
    "min_stop_pct": [None, 3.0, 4.0, 5.0],
    "max_stop_pct": [None, 8.0, 12.0],
    "target_r": [1.5, 2.0, 3.0, 4.0],
    "rel_volume_min": [1.0, 1.2, 1.5, 2.0],
    "rsi_max": [65.0, 70.0, 75.0],
    "pullback_atr": [1.0, 1.5, 2.0],
    "max_ema20_extension_atr": [None, 1.0, 2.0],
    "rs_min": [0.0, 0.03, 0.06],
    "allowed_regimes": [BOTH, ("neutral",), ("bullish",)],
}

# 2*2*3*2 = 24 sets: small on purpose (every extra set is another chance to pick noise).
SWING_WALK_FORWARD_AXES: dict[str, list] = {
    "stop_mode": ["tighter", "wider"],
    "min_stop_pct": [None, 4.0],
    "target_r": [2.0, 3.0, 4.0],
    "allowed_regimes": [BOTH, ("neutral",)],
}


def simulate_swing(market: dict, params: SwingParams, cache: dict, *, fee_bps=10.0, slippage_bps=5.0,
                   start: date | None = None, end: date | None = None, max_open_positions: int = 5,
                   **engine_opts) -> dict[str, Any]:
    return run_strategy_backtests(
        mode="swing", daily_by_symbol=market["daily"], hourly_by_symbol=market["hourly"],
        five_minute_by_symbol={}, one_minute_by_symbol={}, nifty50_daily=market["nifty50"],
        nifty200_daily=market["nifty200"], nifty200_five_minute=(), start_date=start, end_date=end,
        fee_bps_per_side=fee_bps, slippage_bps_per_side=slippage_bps, max_open_positions=max_open_positions,
        swing_params=params, swing_feature_cache=cache, **engine_opts)


def _row(label: str, report: dict) -> dict:
    sel, pool = report["trades"]["swing"], report["qualified_trades"]["swing"]
    s, p = r_summary(sel), r_summary(pool)
    pcts = [t.net_return_pct for t in sel if t.net_r is not None]
    low, high = cluster_bootstrap(sel, lambda v: sum(v) / len(v))
    return {"variant": label, "selected_trades": s["trades"], "mean_r": s["mean_r"], "mean_r_ci90_low": low,
            "mean_r_ci90_high": high, "profit_factor_r": s["profit_factor_r"], "win_rate": s["win_rate"],
            "mean_return_pct": (sum(pcts) / len(pcts)) if pcts else None, "pool_trades": p["trades"],
            "pool_mean_r": p["mean_r"], "pool_profit_factor_r": p["profit_factor_r"]}


def baseline_and_sensitivity(market: dict, base: SwingParams, *, axes=None, **opts) -> list[dict]:
    cache: dict = {}
    rows = [_row("BASELINE", simulate_swing(market, base, cache, **opts))]
    for name, values in (axes or SWING_SENSITIVITY_AXES).items():
        for value in values:
            if getattr(base, name) == value:
                continue
            rows.append(_row(f"{name}={value}", simulate_swing(market, replace(base, **{name: value}), cache, **opts)))
    return rows


def run_swing_walk_forward(market: dict, base: SwingParams, *, first: date, last: date, train_months: int = 24,
                           test_months: int = 6, axes=None, min_train_trades: int = 30,
                           max_open_positions: int = 5, **opts) -> dict:
    cache: dict = {}
    grid = param_grid(base, axes or SWING_WALK_FORWARD_AXES)
    folds = make_calendar_folds(first, last, train_months=train_months, test_months=test_months)
    results = [(p, simulate_swing(market, p, cache, max_open_positions=max_open_positions, **opts)
                ["qualified_trades"]["swing"]) for p in grid]
    out = walk_forward(results, folds, min_train_trades=min_train_trades, max_open_positions=max_open_positions)
    out["grid"], out["folds_defined"] = grid, folds
    out["oos_by_year"] = group_summary(out["oos_trades"], lambda t: local_date(t.candidate.entry_time).year)
    out["oos_by_regime"] = group_summary(out["oos_trades"], lambda t: t.candidate.regime)
    return out


def period_reports(trades) -> dict[str, list[dict]]:
    """Where does the profit come from? by year, quarter, regime, exit reason and stop width."""
    def stop_bucket(t):
        pct = t.candidate.features.get("stop_pct")
        if pct is None:
            return "n/a"
        return "<3%" if pct < 3 else "3-4.5%" if pct < 4.5 else "4.5-6%" if pct < 6 else "6%+"
    return {
        "by_year": group_summary(trades, lambda t: local_date(t.candidate.entry_time).year),
        "by_quarter": group_summary(trades, lambda t: f"{local_date(t.candidate.entry_time).year}Q"
                                    f"{(local_date(t.candidate.entry_time).month - 1) // 3 + 1}"),
        "by_regime": group_summary(trades, lambda t: t.candidate.regime),
        "by_exit_reason": group_summary(trades, lambda t: t.exit_reason),
        "by_stop_width": group_summary(trades, stop_bucket),
    }
