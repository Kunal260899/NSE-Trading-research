"""Exit-policy comparison on a *fixed* set of entries (entries are never re-tuned here).

Every variant is scored in R on the same candidate pool, so differences come only
from the exit rule. Keep grids small: each extra variant is another chance to
pick noise.
"""
from __future__ import annotations

from collections.abc import Sequence
from dataclasses import replace

from trading_assistant.backtesting.engine import select_sequential_trades, simulate_candidate
from trading_assistant.backtesting.stats import cluster_bootstrap, r_summary
from trading_assistant.market.models import Candle
from trading_assistant.strategies.models import TradeCandidate


def default_exit_variants() -> list[dict]:
    variants = [{"name": "fixed_1.5R (control)", "exit_policy": "fixed_1_5r", "r": 1.5}]
    variants += [{"name": f"fixed_{r}R", "exit_policy": "fixed_1_5r", "r": r} for r in (1.0, 1.25, 2.0)]
    variants += [{"name": f"fixed_1.5R+no_progress_{m}m", "exit_policy": "fixed_1_5r", "r": 1.5,
                  "no_progress_minutes": m, "no_progress_r": 0.3} for m in (30, 60)]
    variants += [{"name": f"fixed_1.5R+max_hold_{m}m", "exit_policy": "fixed_1_5r", "r": 1.5,
                  "max_holding_minutes": m} for m in (90, 180)]
    variants += [{"name": f"atr_trail_{k}x_after_{a}R", "exit_policy": "atr_trailing_1r",
                  "trailing_atr_multiple": k, "trailing_activation_r": a}
                 for k in (1.5, 2.0, 3.0) for a in (1.0, 1.5)]
    variants += [{"name": f"partial_{int(f*100)}%_1R_trail_{k}x", "exit_policy": "partial_1r_atr_trail",
                  "partial_exit_fraction": f, "trailing_atr_multiple": k}
                 for f in (0.5,) for k in (2.0, 3.0)]
    return variants


def evaluate_exit_variants(
    candidates: Sequence[TradeCandidate], one_minute_by_symbol: dict[str, Sequence[Candle]],
    variants: Sequence[dict], *, fee_bps: float = 10.0, slippage_bps: float = 5.0,
    max_open_positions: int = 1, benchmark: Sequence[Candle] = (),
) -> list[dict]:
    rows = []
    for variant in variants:
        opts = {k: v for k, v in variant.items() if k not in {"name", "r"}}
        trades = []
        for cand in candidates:
            if "r" in variant:
                risk = cand.reference_price - cand.stop_price
                cand = replace(cand, risk_reward=variant["r"],
                               target_price=cand.reference_price + risk * variant["r"])
            res = simulate_candidate(
                cand, one_minute_by_symbol.get(cand.symbol, ()), benchmark_candles=benchmark,
                fee_bps_per_side=fee_bps, slippage_bps_per_side=slippage_bps, **opts)
            if res:
                trades.append(res)
        selected = select_sequential_trades(trades, max_open_positions=max_open_positions)
        summary = r_summary(selected)
        pool = r_summary(trades)
        low, high = cluster_bootstrap(selected, lambda v: sum(v) / len(v))
        rows.append({"variant": variant["name"], "selected_trades": summary["trades"],
                     "mean_r": summary["mean_r"], "mean_r_ci90_low": low, "mean_r_ci90_high": high,
                     "profit_factor_r": summary["profit_factor_r"], "win_rate": summary["win_rate"],
                     "pool_trades": pool["trades"], "pool_mean_r": pool["mean_r"],
                     "pool_profit_factor_r": pool["profit_factor_r"]})
    return rows
