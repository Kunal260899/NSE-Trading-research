from trading_assistant.backtesting.health import evaluate_strategy_health


def test_negative_or_insufficient_strategy_is_blocked():
    result = evaluate_strategy_health(
        {"trades": 131, "sessions": 50, "expectancy_per_trade_pct": -0.1, "profit_factor": 0.8},
        {"selection_lift_vs_qualified_pool_pct_points": -0.2},
    )
    assert result["status"] == "BLOCKED"
    assert result["buy_alerts_allowed"] is False
    assert len(result["failures"]) >= 2


def test_positive_sufficient_research_sample_is_not_live_approval():
    result = evaluate_strategy_health(
        {"trades": 150, "sessions": 50, "expectancy_per_trade_pct": 0.1, "profit_factor": 1.4},
        {"selection_lift_vs_qualified_pool_pct_points": 0.05},
    )
    assert result["status"] == "RESEARCH_PASS_NOT_LIVE_APPROVAL"
    assert result["buy_alerts_allowed"] is False
