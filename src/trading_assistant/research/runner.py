"""Orchestration for pullback research: baseline, one-at-a-time sensitivity, walk-forward,
exit comparison and ranking diagnostics. All functions take an in-memory `market` dict
(same layout as research.synthetic.make_market) so they are testable offline."""
from __future__ import annotations

from dataclasses import replace
from datetime import date, time
from typing import Any

from trading_assistant.backtesting.engine import (
    min_affordable_quantity_check, run_strategy_backtests, select_sequential_trades,
)
from trading_assistant.backtesting.stats import cluster_bootstrap, r_summary
from trading_assistant.research.exit_research import default_exit_variants, evaluate_exit_variants
from trading_assistant.research.ranking_analysis import (
    feature_vs_r, lift_decomposition, score_resolution, selection_policy_comparison,
)
from trading_assistant.research.walk_forward import make_folds, param_grid, walk_forward
from trading_assistant.strategies.common import local_date
from trading_assistant.strategies.intraday_pullback import PullbackParams

# One-at-a-time sensitivity axes (each varied from the baseline, others held fixed).
SENSITIVITY_AXES: dict[str, list] = {
    "max_depth_atr": [0.5, 0.75, 1.0, 1.25],
    "rsi_min": [45.0, 50.0, 55.0],
    "rsi_max": [70.0, 75.0, 80.0],
    "rel_volume_min": [1.5, 2.0, 2.5, 3.0],
    "rel_volume_max": [None, 3.0, 4.0],
    "tod_rel_volume_min": [None, 1.5, 2.0],
    "max_extension_ema20_atr": [1.0, 1.5, 2.0, 3.0],
    "min_recovery_close_above_prior_high_atr": [0.0, 0.1, 0.25],
    "earliest_entry": [None, time(9, 45), time(10, 15)],
    "entry_cutoff": [None, time(14, 30)],
    "allowed_regimes": [("bullish", "neutral"), ("neutral",), ("bullish",)],
    "max_cost_r": [None, 0.5, 0.35, 0.25],
}

# Deliberately small walk-forward grid: 3*2*2*2 = 24 parameter sets (more sets = more luck).
WALK_FORWARD_AXES: dict[str, list] = {
    "max_depth_atr": [0.5, 0.75, 1.0],
    "rel_volume_min": [1.5, 2.0],
    "earliest_entry": [None, time(9, 45)],
    "max_cost_r": [None, 0.35],
}


def simulate_params(market: dict, params: PullbackParams, cache: dict, *, fee_bps=10.0, slippage_bps=5.0,
                    start: date | None = None, end: date | None = None, **engine_opts) -> dict[str, Any]:
    return run_strategy_backtests(
        mode="intraday", daily_by_symbol=market["daily"], hourly_by_symbol=market["hourly"],
        five_minute_by_symbol=market["five"], one_minute_by_symbol=market["one"],
        nifty50_daily=market["nifty50"], nifty200_daily=market["nifty200"],
        nifty200_five_minute=market["nifty200_5m"], start_date=start, end_date=end,
        intraday_setup="pullback", pullback_params=params, feature_cache=cache,
        fee_bps_per_side=fee_bps, slippage_bps_per_side=slippage_bps, **engine_opts)


def _row(label: str, report: dict) -> dict:
    pool = report["qualified_trades"]["intraday"]
    sel = report["trades"]["intraday"]
    s, p = r_summary(sel), r_summary(pool)
    low, high = cluster_bootstrap(sel, lambda v: sum(v) / len(v))
    return {"variant": label, "selected_trades": s["trades"], "mean_r": s["mean_r"],
            "mean_r_ci90_low": low, "mean_r_ci90_high": high, "profit_factor_r": s["profit_factor_r"],
            "win_rate": s["win_rate"], "median_r": s["median_r"], "pool_trades": p["trades"],
            "pool_mean_r": p["mean_r"], "pool_profit_factor_r": p["profit_factor_r"]}


def baseline_and_sensitivity(market: dict, base: PullbackParams, *, axes=None, **opts) -> list[dict]:
    cache: dict = {}
    rows = [_row("BASELINE", simulate_params(market, base, cache, **opts))]
    for name, values in (axes or SENSITIVITY_AXES).items():
        for value in values:
            if getattr(base, name) == value:
                continue
            rows.append(_row(f"{name}={value}", simulate_params(market, replace(base, **{name: value}), cache, **opts)))
    return rows


def run_walk_forward(market: dict, base: PullbackParams, *, train_sessions: int, test_sessions: int,
                     axes=None, min_train_trades: int = 30, capital_filter: float | None = None,
                     risk_pct: float = 0.5, **opts) -> dict:
    cache: dict = {}
    grid = param_grid(base, axes or WALK_FORWARD_AXES)
    sessions = market["session_days"] if "session_days" in market else sorted(
        {local_date(c.start_time) for c in next(iter(market["five"].values()))})
    folds = make_folds(sessions, train_sessions=train_sessions, test_sessions=test_sessions)
    results = [(p, simulate_params(market, p, cache, **opts)["qualified_trades"]["intraday"]) for p in grid]
    eligible = None
    if capital_filter:
        eligible = min_affordable_quantity_check(capital=capital_filter, risk_per_trade_pct=risk_pct)
    out = walk_forward(results, folds, min_train_trades=min_train_trades, eligible=eligible)
    out["grid"] = grid
    out["folds_defined"] = folds
    return out


def exit_and_ranking_reports(market: dict, base: PullbackParams, **opts) -> dict:
    cache: dict = {}
    report = simulate_params(market, base, cache, **opts)
    candidates = report["qualified_candidates"]["intraday"]
    exits = evaluate_exit_variants(candidates, market["one"], default_exit_variants(),
                                   benchmark=market["nifty200_5m"])
    pool = report["qualified_trades"]["intraday"]
    sel = report["trades"]["intraday"]
    return {"exit_variants": exits, "score_resolution": score_resolution(pool),
            "feature_vs_r": feature_vs_r(pool), "policy_comparison": selection_policy_comparison(pool),
            "lift_decomposition": lift_decomposition(sel, pool)}
