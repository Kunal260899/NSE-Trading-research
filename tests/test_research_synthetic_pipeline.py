from datetime import time

from trading_assistant.backtesting.engine import run_strategy_backtests
from trading_assistant.research.synthetic import make_market
from trading_assistant.strategies.intraday_pullback import PullbackParams


def _run(market, **kwargs):
    return run_strategy_backtests(
        mode="intraday", daily_by_symbol=market["daily"], hourly_by_symbol=market["hourly"],
        five_minute_by_symbol=market["five"], one_minute_by_symbol=market["one"],
        nifty50_daily=market["nifty50"], nifty200_daily=market["nifty200"],
        nifty200_five_minute=market["nifty200_5m"], intraday_setup="pullback", **kwargs,
    )


def test_pullback_backtest_runs_end_to_end_on_synthetic_data_and_records_features():
    market = make_market([f"S{i:02d}" for i in range(12)], sessions=12, seed=3)
    loose = PullbackParams(rel_volume_min=1.2, min_score=60.0)
    report = _run(market, pullback_params=loose, intraday_relative_volume_min=1.2, minimum_score=60.0)
    pool = report["qualified_trades"]["intraday"]
    assert len(pool) > 0
    sample = pool[0]
    assert sample.net_risk_per_share > 0 and sample.net_r is not None
    assert {"rsi", "rel_volume", "pullback_depth_atr", "minutes_from_open"} <= set(sample.candidate.features)


def test_stricter_params_never_add_candidates():
    market = make_market([f"S{i:02d}" for i in range(10)], sessions=12, seed=5)
    cache = {}
    # min_score=0: the score depends on which pullback bar is deepest, so it is not monotone in
    # strictness; with it disabled, tightening a hard filter can only remove candidates.
    loose = PullbackParams(rel_volume_min=1.2, min_score=0.0, cooldown_bars=0)
    strict = PullbackParams(rel_volume_min=1.2, min_score=0.0, cooldown_bars=0, rsi_min=58.0,
                            max_depth_atr=0.4, earliest_entry=time(10, 0))
    a = _run(market, pullback_params=loose, feature_cache=cache)["qualified_candidates"]["intraday"]
    b = _run(market, pullback_params=strict, feature_cache=cache)["qualified_candidates"]["intraday"]
    key = lambda c: (c.symbol, c.signal_time)
    assert {key(c) for c in b} <= {key(c) for c in a}
    assert len(b) <= len(a)


def test_no_progress_exit_triggers_on_flat_trade():
    market = make_market([f"S{i:02d}" for i in range(12)], sessions=12, seed=3)
    loose = PullbackParams(rel_volume_min=1.2, min_score=60.0)
    report = _run(market, pullback_params=loose, no_progress_minutes=5, no_progress_r=5.0)
    reasons = {t.exit_reason for t in report["qualified_trades"]["intraday"]}
    assert "no_progress_exit" in reasons
