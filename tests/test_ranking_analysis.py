from datetime import datetime, timedelta, timezone

from trading_assistant.backtesting.models import TradeResult
from trading_assistant.research.ranking_analysis import (
    bucket_table, feature_vs_r, lift_decomposition, score_resolution, selection_policy_comparison,
)
from trading_assistant.strategies.models import TradeCandidate


def _t(i, r, score=80.0, rel=2.0, minute=0, symbol=None):
    t0 = datetime(2026, 3, 2, 4, 0, tzinfo=timezone.utc) + timedelta(days=i // 3, minutes=minute + (i % 3) * 20)
    c = TradeCandidate("intraday", symbol or f"S{i}", t0, t0, t0, 100, 99, 101.5, score, 1.5, "bullish",
                       1.0, ("x",), 1.0, features={"rel_volume": rel})
    return TradeResult(c, t0 + timedelta(minutes=5), 100, 100 + r, r, r, r, r, "target", net_risk_per_share=1.0)


def test_score_resolution_flags_ties():
    pool = [_t(i, 0.1, score=80.0) for i in range(12)]
    info = score_resolution(pool)
    assert info["distinct_scores"] == 1 and info["most_common_share"] == 1.0


def test_feature_vs_r_detects_monotonic_relationship_and_bucketing():
    pool = [_t(i, r=i / 10.0, rel=1.0 + i / 10.0) for i in range(30)]
    table = {row["feature"]: row for row in feature_vs_r(pool)}
    assert table["rel_volume"]["spearman_vs_r"] > 0.99
    buckets = bucket_table(pool, "rel_volume", [2.0, 3.0])
    assert [b["bucket"] for b in buckets] == ["<2.0", "2.0-3.0", ">=3.0"]


def test_policy_comparison_includes_random_baseline_and_runs():
    pool = [_t(i, r=(i % 5) - 2.0, score=70 + i % 7, rel=2 + (i % 4)) for i in range(40)]
    out = selection_policy_comparison(pool, random_draws=20)
    assert "random_baseline" in out and "score_desc" in out and "rel_volume_desc" in out


def test_lift_decomposition_adds_up():
    pool = [_t(i, r=(1.0 if i % 2 else -1.0), minute=(i % 2) * 90) for i in range(30)]
    out = lift_decomposition(pool[:10], pool)
    assert abs(out["timing_component_r"] + out["within_slot_component_r"] - out["total_lift_r"]) < 1e-9
