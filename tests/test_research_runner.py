from trading_assistant.research.runner import (
    baseline_and_sensitivity, exit_and_ranking_reports, run_walk_forward,
)
from trading_assistant.research.synthetic import make_market
from trading_assistant.strategies.intraday_pullback import PullbackParams

LOOSE = PullbackParams(rel_volume_min=1.2, min_score=60.0)


def test_sensitivity_and_exit_and_ranking_reports_run_on_synthetic_market():
    market = make_market([f"S{i:02d}" for i in range(14)], sessions=14, seed=4)
    rows = baseline_and_sensitivity(market, LOOSE, axes={"max_depth_atr": [0.5, 1.0], "rsi_min": [55.0]})
    assert rows[0]["variant"] == "BASELINE" and len(rows) == 4
    reports = exit_and_ranking_reports(market, LOOSE)
    assert reports["exit_variants"][0]["variant"].startswith("fixed_1.5R")
    assert "random_baseline" in reports["policy_comparison"]


def test_walk_forward_negative_control_finds_no_robust_edge_in_random_data():
    """Random-walk prices have no edge: out-of-sample mean R must not look like a discovery."""
    market = make_market([f"S{i:02d}" for i in range(25)], sessions=30, seed=21)
    out = run_walk_forward(market, LOOSE, train_sessions=15, test_sessions=7,
                           axes={"max_depth_atr": [0.5, 1.0], "rsi_max": [70.0, 75.0]},
                           min_train_trades=5)
    summary = out["oos_summary"]
    assert summary["trades"] == 0 or summary["mean_r"] < 0.5   # costs make random data negative-ish


def test_cost_r_filter_removes_tight_stop_trades_and_positive_control_is_detected():
    from trading_assistant.backtesting.stats import r_summary
    from trading_assistant.research.runner import simulate_params
    from dataclasses import replace
    market = make_market([f"S{i:02d}" for i in range(20)], sessions=24, seed=1, trend_persistence=0.995)
    base = simulate_params(market, LOOSE, {})["qualified_candidates"]["intraday"]
    tight = simulate_params(market, replace(LOOSE, max_cost_r=0.2), {})["qualified_candidates"]["intraday"]
    assert len(tight) <= len(base)
    assert all(c.features["cost_r_est"] <= 0.2 + 1e-9 for c in tight)
    # Positive control: the machinery must see momentum when momentum exists.
    trail = simulate_params(market, LOOSE, {}, exit_policy="atr_trailing_1r")["qualified_trades"]["intraday"]
    assert r_summary(trail)["mean_r"] > 0.5


def test_iid_negative_control_loses_money_after_costs():
    from trading_assistant.backtesting.stats import r_summary
    from trading_assistant.research.runner import simulate_params
    market = make_market([f"S{i:02d}" for i in range(20)], sessions=24, seed=1)
    pool = simulate_params(market, LOOSE, {})["qualified_trades"]["intraday"]
    assert r_summary(pool)["mean_r"] < 0.0
