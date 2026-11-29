from datetime import datetime, timedelta, timezone

from trading_assistant.backtesting.models import TradeResult
from trading_assistant.backtesting.stats import cluster_bootstrap, r_summary, robust_score
from trading_assistant.strategies.models import TradeCandidate


def _trade(day, r, risk=1.0, reason="target"):
    t0 = datetime(2026, 11, 2, 4, 0, tzinfo=timezone.utc) + timedelta(days=day)
    c = TradeCandidate("intraday", "ABC", t0, t0, t0, 100, 99, 101.5, 80, 1.5,
                       "bullish", 1.0, ("x",), 1.0)
    return TradeResult(c, t0 + timedelta(hours=1), 100, 100 + r * risk, r * risk, r * risk,
                       r * risk, r * risk, reason, net_risk_per_share=risk)


def test_r_summary_uses_risk_units():
    trades = [_trade(0, 1.5), _trade(1, -1.0), _trade(2, -1.0), _trade(3, 1.5, risk=2.0)]
    s = r_summary(trades)
    assert s["trades"] == 4 and abs(s["mean_r"] - 0.25) < 1e-9
    assert abs(s["profit_factor_r"] - 1.5) < 1e-9


def test_open_marks_are_excluded():
    assert r_summary([_trade(0, 1.0, reason="data_end_mark")])["trades"] == 0


def test_cluster_bootstrap_interval_contains_sample_mean_and_needs_days():
    trades = [_trade(d, 1.0 if d % 2 else -0.5) for d in range(20)]
    low, high = cluster_bootstrap(trades, lambda v: sum(v) / len(v), resamples=500)
    assert low <= 0.25 <= high
    assert cluster_bootstrap(trades[:2], lambda v: sum(v) / len(v)) == (None, None)


def test_robust_score_penalises_small_samples():
    few = [_trade(d, 1.0) for d in range(5)]
    assert robust_score(few, min_trades=30) == float("-inf")
