from datetime import datetime, timezone

from trading_assistant.backtesting.diagnostics import build_trade_diagnostics
from trading_assistant.backtesting.models import TradeResult
from trading_assistant.strategies.models import TradeCandidate


def test_diagnostics_group_qualified_trades_by_ist_hour_rsi_volume_and_score():
    stamp = datetime(2026, 11, 20, 4, 15, tzinfo=timezone.utc)  # 09:45 IST
    candidate = TradeCandidate(
        strategy="intraday", symbol="ABC", signal_time=stamp,
        confirmation_time=stamp, entry_time=stamp,
        reference_price=100, stop_price=95, target_price=107.5,
        score=96, risk_reward=1.5, regime="neutral", risk_multiplier=0.5,
        reasons=("RSI momentum 63.0", "Relative volume 2.15x"), atr_value=2,
    )
    trade = TradeResult(
        candidate=candidate, exit_time=stamp, entry_fill=100, exit_fill=101,
        gross_pnl_per_share=1, net_pnl_per_share=.8,
        gross_return_pct=1, net_return_pct=.8, exit_reason="target",
        expected_net_reward_risk=1.5,
    )

    rows = build_trade_diagnostics([trade])
    buckets = {(row["dimension"], row["bucket"]): row for row in rows}

    assert buckets[("entry_hour_ist", "09:00-09:59")]["trades"] == 1
    assert buckets[("rsi_band", "60-64.99")]["win_rate_pct"] == 100
    assert buckets[("relative_volume_band", "2-2.99x")]["average_net_return_pct"] == .8
    assert buckets[("score_band", "96-99.99")]["average_expected_net_reward_risk"] == 1.5
    assert buckets[("market_regime", "neutral")]["profit_factor"] == "inf"


def test_pullback_rsi_reason_text_and_feature_values_are_diagnosed():
    from datetime import datetime, timedelta, timezone
    from trading_assistant.backtesting.diagnostics import build_trade_diagnostics
    from trading_assistant.backtesting.models import TradeResult
    from trading_assistant.strategies.models import TradeCandidate

    t0 = datetime(2026, 3, 2, 4, 0, tzinfo=timezone.utc)
    legacy = TradeCandidate("intraday", "ABC", t0, t0, t0, 100, 99, 101.5, 80, 1.5, "bullish", 1.0,
                            ("RSI recovery momentum 63.2", "Recovery relative volume 2.40x"), 1.0)
    featured = TradeCandidate("intraday", "XYZ", t0, t0, t0, 100, 99, 101.5, 80, 1.5, "bullish", 1.0,
                              ("x",), 1.0, features={"rsi": 52.0, "rel_volume": 3.5, "minutes_from_open": 10.0})
    trades = [TradeResult(c, t0 + timedelta(minutes=5), 100, 101, 1, 1, 1, 1, "target") for c in (legacy, featured)]
    rows = {(r["dimension"], r["bucket"]) for r in build_trade_diagnostics(trades)}
    assert ("rsi_band", "60-64.99") in rows and ("rsi_band", "50-54.99") in rows
    assert ("relative_volume_band", "3-4.99x") in rows and ("minutes_from_open", "first 30m") in rows
