from datetime import datetime, timedelta, timezone

import pytest

from trading_assistant.backtesting.engine import _price_at_or_before, simulate_candidate, simulate_paper_portfolio
from trading_assistant.backtesting.metrics import calculate_metrics, spearman_correlation
from trading_assistant.market.models import Candle
from trading_assistant.strategies.models import TradeCandidate


def bar(index, *, open_, high, low, close, timeframe=60):
    start = datetime(2026, 11, 20, 4, 0, tzinfo=timezone.utc) + timedelta(seconds=index * timeframe)
    return Candle("ABC", "NSE", timeframe, start, start + timedelta(seconds=timeframe),
                  open_, high, low, close, 1000, 0, "test")


def trade_candidate(entry_time):
    return TradeCandidate(
        strategy="intraday", symbol="ABC", signal_time=entry_time - timedelta(minutes=2),
        confirmation_time=entry_time - timedelta(minutes=1), entry_time=entry_time,
        reference_price=100, stop_price=95, target_price=107.5,
        score=90, risk_reward=1.5, regime="bullish", risk_multiplier=1,
        reasons=("test",), atr_value=2,
    )


def test_simulator_assumes_stop_first_when_stop_and_target_hit_same_bar():
    bars = [bar(0, open_=100, high=108, low=94, close=103), bar(1, open_=103, high=104, low=102, close=103)]
    result = simulate_candidate(
        trade_candidate(bars[0].start_time), bars,
        fee_bps_per_side=0, slippage_bps_per_side=0,
    )
    assert result is not None
    assert result.exit_reason == "stop_loss"
    assert result.exit_fill == 95
    assert result.net_pnl_per_share == pytest.approx(-5)


def test_cost_aware_execution_rebases_target_to_executable_entry_and_costs():
    entry = datetime(2026, 11, 20, 4, 0, tzinfo=timezone.utc)
    bars = [
        bar(0, open_=100, high=103, low=99, close=102),
        bar(1, open_=102, high=120, low=101, close=119),
    ]
    result = simulate_candidate(
        trade_candidate(entry), bars,
        fee_bps_per_side=10, slippage_bps_per_side=5,
        execution_level_policy="cost-aware",
    )
    assert result is not None
    assert result.execution_level_policy == "cost-aware"
    assert result.planned_target_price == pytest.approx(107.5)
    assert result.candidate.target_price > result.planned_target_price
    assert result.expected_net_reward_risk == pytest.approx(1.5)

    fee_rate = 10 / 10_000
    entry_cash_out = result.entry_fill * (1 + fee_rate)
    stop_fill = result.candidate.stop_price * (1 - 5 / 10_000)
    stop_cash_in = stop_fill * (1 - fee_rate)
    target_fill = result.candidate.target_price * (1 - 5 / 10_000)
    target_cash_in = target_fill * (1 - fee_rate)
    actual_expected_rr = (target_cash_in - entry_cash_out) / (entry_cash_out - stop_cash_in)
    assert actual_expected_rr == pytest.approx(1.5)


def test_legacy_execution_policy_preserves_original_target():
    entry = datetime(2026, 11, 20, 4, 0, tzinfo=timezone.utc)
    bars = [bar(0, open_=100, high=103, low=99, close=102),
            bar(1, open_=102, high=120, low=101, close=119)]
    result = simulate_candidate(
        trade_candidate(entry), bars,
        fee_bps_per_side=10, slippage_bps_per_side=5,
        execution_level_policy="legacy",
    )
    assert result is not None
    assert result.candidate.target_price == pytest.approx(107.5)
    assert result.execution_level_policy == "legacy"
    assert result.expected_net_reward_risk < 1.5


def test_intraday_history_ending_mid_session_is_not_counted_as_a_closed_trade():
    bars = [bar(0, open_=100, high=101, low=99, close=100), bar(1, open_=100, high=102, low=99, close=101)]
    result = simulate_candidate(
        trade_candidate(bars[0].start_time), bars,
        fee_bps_per_side=0, slippage_bps_per_side=0,
    )
    assert result is not None
    assert result.exit_reason == "data_end_mark"
    assert result.exit_fill == 101


def test_simulator_flattens_intraday_when_last_bar_reaches_exchange_close():
    session_close_start = datetime(2026, 11, 20, 9, 59, tzinfo=timezone.utc)  # 15:29 IST
    close_bar = Candle(
        "ABC", "NSE", 60, session_close_start, session_close_start + timedelta(minutes=1),
        100, 102, 99, 101, 1000, 0, "test",
    )
    result = simulate_candidate(
        trade_candidate(session_close_start), [close_bar],
        fee_bps_per_side=0, slippage_bps_per_side=0,
    )
    assert result is not None
    assert result.exit_reason == "session_flatten"
    assert result.exit_fill == 101


def test_metrics_compute_win_rate_profit_factor_and_rank_correlation():
    t = datetime(2026, 11, 20, 4, 0, tzinfo=timezone.utc)
    from trading_assistant.backtesting.models import TradeResult
    rows = []
    for index, (score, pnl) in enumerate(((70, 1), (80, 2), (90, -1))):
        candidate = TradeCandidate(
            "intraday", chr(65 + index), t + timedelta(minutes=index),
            t, t, 100, 95, 107.5, score, 1.5, "bullish", 1, ("test",), 2,
        )
        rows.append(TradeResult(candidate, t, 100, 100 + pnl, pnl, pnl,
                                pnl, pnl, "target" if pnl > 0 else "stop"))
    metrics = calculate_metrics(rows)
    assert metrics["trades"] == 3
    assert metrics["wins"] == 2
    assert metrics["win_rate_pct"] == pytest.approx(200 / 3)
    assert metrics["profit_factor"] == pytest.approx(3.0)
    assert spearman_correlation([1, 2, 3], [3, 2, 1]) == pytest.approx(-1.0)


def test_portfolio_rejects_positions_that_exceed_risk_budget():
    entry_time = datetime(2026, 11, 20, 4, 0, tzinfo=timezone.utc)
    result = simulate_candidate(
        trade_candidate(entry_time),
        [bar(0, open_=100, high=101, low=99, close=100), bar(1, open_=101, high=102, low=100, close=101)],
        fee_bps_per_side=0, slippage_bps_per_side=0,
    )
    assert result is not None
    portfolio = simulate_paper_portfolio([result], starting_capital=1000, risk_per_trade_pct=0.2)
    assert portfolio["accepted_positions"] == 0
    assert portfolio["rejections"]["insufficient_capital_or_risk_budget"] == 1
    assert portfolio["realized_equity_max_drawdown_pct"] == 0


def test_benchmark_close_is_not_available_until_daily_candle_end_time():
    start = datetime(2026, 11, 19, 18, 30, tzinfo=timezone.utc)
    daily_previous = Candle(
        "NIFTY200", "NSE", 86400, start, start + timedelta(days=1),
        100, 102, 99, 101, 100_000, 0, "test",
    )
    daily_current = Candle(
        "NIFTY200", "NSE", 86400, start + timedelta(days=1), start + timedelta(days=2),
        101, 105, 100, 104, 110_000, 0, "test",
    )
    during_current_session = start + timedelta(days=1, hours=5)
    assert _price_at_or_before([daily_previous, daily_current], during_current_session) == 101
    after_current_session = start + timedelta(days=2)
    assert _price_at_or_before([daily_previous, daily_current], after_current_session) == 104


def test_profit_factor_uses_net_pnl_after_fees():
    from trading_assistant.backtesting.models import TradeResult
    timestamp = datetime(2026, 11, 20, 4, 0, tzinfo=timezone.utc)
    candidates = [
        TradeCandidate("intraday", "WIN", timestamp, timestamp, timestamp,
                       100, 95, 107.5, 90, 1.5, "bullish", 1, ("test",), 2),
        TradeCandidate("intraday", "LOSS", timestamp, timestamp, timestamp,
                       100, 95, 107.5, 80, 1.5, "bullish", 1, ("test",), 2),
    ]
    trades = [
        TradeResult(candidates[0], timestamp, 100, 105, 5, 4, 5, 4, "target"),
        TradeResult(candidates[1], timestamp, 100, 98, -2, -3, -2, -3, "stop"),
    ]
    metrics = calculate_metrics(trades)
    assert metrics["profit_factor"] == pytest.approx(4 / 3)
    assert metrics["gross_profit_factor"] == pytest.approx(2.5)


def test_profit_factor_is_normalized_by_return_not_nominal_share_price():
    from trading_assistant.backtesting.models import TradeResult
    timestamp = datetime(2026, 11, 20, 4, 0, tzinfo=timezone.utc)
    low_price = TradeCandidate(
        "intraday", "LOW", timestamp, timestamp, timestamp,
        100, 95, 107.5, 90, 1.5, "bullish", 1, ("test",), 2,
    )
    high_price = TradeCandidate(
        "intraday", "HIGH", timestamp, timestamp, timestamp,
        2000, 1900, 2150, 80, 1.5, "bullish", 1, ("test",), 40,
    )
    rows = [
        TradeResult(low_price, timestamp, 100, 102, 2, 1.8, 2, 1.8, "target"),
        TradeResult(high_price, timestamp, 2000, 1980, -20, -24, -1, -1.2, "stop"),
    ]
    metrics = calculate_metrics(rows)
    assert metrics["profit_factor"] == pytest.approx(1.5)
    assert metrics["expectancy_per_trade_pct"] == pytest.approx(0.3)


def test_incomplete_marks_are_excluded_from_completed_metrics_and_win_rate_denominator():
    from trading_assistant.backtesting.models import TradeResult
    timestamp = datetime(2026, 11, 20, 4, 0, tzinfo=timezone.utc)
    completed_candidate = TradeCandidate(
        "intraday", "DONE", timestamp, timestamp, timestamp,
        100, 95, 107.5, 90, 1.5, "bullish", 1, ("test",), 2,
    )
    open_candidate = TradeCandidate(
        "intraday", "OPEN", timestamp + timedelta(minutes=1), timestamp,
        timestamp, 100, 95, 107.5, 80, 1.5, "bullish", 1, ("test",), 2,
    )
    completed = TradeResult(completed_candidate, timestamp, 100, 102, 2, 1.8, 2, 1.8, "target")
    open_mark = TradeResult(open_candidate, timestamp, 100, 110, 10, 9.8, 10, 9.8, "data_end_mark")
    metrics = calculate_metrics([completed, open_mark])
    assert metrics["trades"] == 1
    assert metrics["simulated_trade_records"] == 2
    assert metrics["open_at_data_end"] == 1
    assert metrics["wins"] == 1
    assert metrics["win_rate_pct"] == 100.0
    assert metrics["average_net_return_pct"] == pytest.approx(1.8)


def test_intrabar_stop_exit_is_timestamped_at_candle_end_for_sequential_reentry():
    entry = datetime(2026, 11, 20, 4, 0, tzinfo=timezone.utc)
    bars = [
        bar(0, open_=100, high=101, low=94, close=96),
        bar(1, open_=96, high=100, low=95, close=99),
    ]
    result = simulate_candidate(
        trade_candidate(entry), bars,
        fee_bps_per_side=0, slippage_bps_per_side=0,
    )
    assert result is not None
    assert result.exit_reason == "stop_loss"
    assert result.exit_time == bars[0].end_time


def test_backtest_engine_can_route_to_pullback_intraday_setup(monkeypatch):
    import trading_assistant.backtesting.engine as engine

    entry = datetime(2026, 11, 20, 4, 0, tzinfo=timezone.utc)
    candidate = TradeCandidate(
        strategy="intraday", symbol="ABC", signal_time=entry - timedelta(minutes=2),
        confirmation_time=entry - timedelta(minutes=1), entry_time=entry,
        reference_price=100, stop_price=95, target_price=107.5,
        score=88, risk_reward=1.5, regime="bullish", risk_multiplier=1,
        reasons=("pullback test",), atr_value=2,
        setup_variant="pullback_momentum",
    )
    monkeypatch.setattr(
        engine, "generate_intraday_pullback_candidates",
        lambda *args, **kwargs: (candidate,),
    )
    monkeypatch.setattr(
        engine, "generate_intraday_candidates",
        lambda *args, **kwargs: pytest.fail("breakout generator should not be called"),
    )
    bars = [
        bar(0, open_=100, high=101, low=99, close=100),
        bar(1, open_=100, high=109, low=99, close=108),
    ]
    report = engine.run_strategy_backtests(
        mode="intraday", daily_by_symbol={}, hourly_by_symbol={},
        five_minute_by_symbol={}, one_minute_by_symbol={"ABC": bars},
        nifty50_daily=(), nifty200_daily=(), start_date=None, end_date=None,
        selection_mode="sequential", max_open_positions=1,
        execution_level_policy="legacy", intraday_setup="pullback",
        fee_bps_per_side=0, slippage_bps_per_side=0,
    )
    assert report["intraday_setup"] == "pullback"
    assert len(report["trades"]["intraday"]) == 1
    assert report["trades"]["intraday"][0].candidate.setup_variant == "pullback_momentum"


def test_partial_one_r_scale_out_trails_remaining_half_on_later_bars():
    from trading_assistant.backtesting.models import ExitLeg

    entry = datetime(2026, 11, 20, 4, 0, tzinfo=timezone.utc)
    bars = [
        bar(0, open_=100, high=101, low=99, close=100),
        bar(1, open_=100, high=106, low=99, close=105),
        bar(2, open_=104, high=105, low=101, close=103),
    ]
    result = simulate_candidate(
        trade_candidate(entry), bars,
        fee_bps_per_side=0, slippage_bps_per_side=0,
        exit_policy="partial_1r_atr_trail", partial_exit_fraction=0.5,
        trailing_atr_multiple=2.0,
    )
    assert result is not None
    assert result.exit_policy == "partial_1r_atr_trail"
    assert result.first_scale_price == pytest.approx(105.0)
    assert result.first_scale_r == pytest.approx(1.0)
    assert result.expected_net_reward_risk is None  # runner has no fixed target
    assert len(result.exit_legs) == 2
    assert [leg.fraction for leg in result.exit_legs] == pytest.approx([0.5, 0.5])
    assert [leg.raw_price for leg in result.exit_legs] == pytest.approx([105.0, 102.0])
    assert result.exit_legs[0].reason == "partial_1r_target"
    assert result.exit_legs[1].reason == "atr_trailing_stop"
    assert result.exit_reason == "partial_1r_then_atr_trailing_stop"
    assert result.exit_fill == pytest.approx(103.5)
    assert result.net_return_pct == pytest.approx(3.5)


def test_atr_trailing_arms_at_one_r_and_stop_updates_only_for_next_bar():
    entry = datetime(2026, 11, 20, 4, 0, tzinfo=timezone.utc)
    bars = [
        bar(0, open_=100, high=101, low=99, close=100),
        # This bar reaches +1R. Its high ratchets the stop to 105, but its own
        # low must not hit the newly created stop (which would be look-ahead).
        bar(1, open_=100, high=109, low=103, close=108),
        bar(2, open_=106, high=107, low=104, close=105),
    ]
    result = simulate_candidate(
        trade_candidate(entry), bars,
        fee_bps_per_side=0, slippage_bps_per_side=0,
        exit_policy="atr_trailing_1r", trailing_atr_multiple=2.0,
    )
    assert result is not None
    assert result.exit_policy == "atr_trailing_1r"
    assert result.expected_net_reward_risk is None
    assert result.exit_reason == "atr_trailing_stop"
    assert result.exit_fill == pytest.approx(105.0)
    assert result.exit_time == bars[2].end_time
    assert len(result.exit_legs) == 1
    assert result.exit_legs[0].fraction == pytest.approx(1.0)


def test_stop_takes_precedence_when_same_bar_hits_initial_stop_and_one_r_trigger():
    entry = datetime(2026, 11, 20, 4, 0, tzinfo=timezone.utc)
    bars = [
        bar(0, open_=100, high=101, low=99, close=100),
        bar(1, open_=100, high=106, low=94, close=104),
    ]
    result = simulate_candidate(
        trade_candidate(entry), bars,
        fee_bps_per_side=0, slippage_bps_per_side=0,
        exit_policy="partial_1r_atr_trail",
    )
    assert result is not None
    assert result.exit_reason == "stop_loss"
    assert len(result.exit_legs) == 1
    assert result.exit_legs[0].fraction == pytest.approx(1.0)
    assert result.exit_fill == pytest.approx(95.0)


def test_partial_exit_at_data_end_is_still_classified_as_open_mark():
    from trading_assistant.backtesting.metrics import calculate_metrics
    from trading_assistant.backtesting.models import is_data_end_mark

    entry = datetime(2026, 11, 20, 4, 0, tzinfo=timezone.utc)
    bars = [
        bar(0, open_=100, high=101, low=99, close=100),
        bar(1, open_=100, high=106, low=99, close=105),
    ]
    result = simulate_candidate(
        trade_candidate(entry), bars,
        fee_bps_per_side=0, slippage_bps_per_side=0,
        exit_policy="partial_1r_atr_trail",
    )
    assert result is not None
    assert result.exit_reason == "partial_1r_then_data_end_mark"
    assert is_data_end_mark(result.exit_reason)
    metrics = calculate_metrics([result])
    assert metrics["trades"] == 0
    assert metrics["open_at_data_end"] == 1
