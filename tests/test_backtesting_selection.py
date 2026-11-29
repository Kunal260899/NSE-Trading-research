from datetime import datetime, timedelta, timezone

import pytest

from trading_assistant.backtesting.metrics import compare_top_selection
from trading_assistant.backtesting.models import TradeResult
from trading_assistant.strategies.models import TradeCandidate


def _trade(symbol, signal_time, ret, score):
    candidate = TradeCandidate(
        strategy="intraday", symbol=symbol, signal_time=signal_time,
        confirmation_time=signal_time + timedelta(minutes=1),
        entry_time=signal_time + timedelta(minutes=2),
        reference_price=100, stop_price=95, target_price=107.5, score=score,
        risk_reward=1.5, regime="bullish", risk_multiplier=1, reasons=("test",), atr_value=2,
    )
    return TradeResult(
        candidate=candidate, exit_time=signal_time + timedelta(minutes=30),
        entry_fill=100, exit_fill=100 + ret, gross_pnl_per_share=ret,
        net_pnl_per_share=ret, gross_return_pct=ret, net_return_pct=ret,
        exit_reason="test",
    )


def test_top_five_selection_comparison_compares_to_full_qualified_pool():
    stamp = datetime(2026, 11, 20, 4, 0, tzinfo=timezone.utc)
    pool = [_trade("A", stamp, 5, 95), _trade("B", stamp, 3, 90), _trade("C", stamp, -2, 80)]
    selected = [pool[0], pool[1]]
    comparison = compare_top_selection(selected, pool)
    assert comparison["selected_trades"] == 2
    assert comparison["qualified_trades"] == 3
    assert comparison["top_n_average_net_return_pct"] == 4
    assert comparison["qualified_pool_average_net_return_pct"] == 2
    assert comparison["top_n_lift_vs_qualified_pool_pct_points"] == 2
    assert comparison["average_hindsight_best_qualified_return_pct"] == 5
    assert comparison["average_top_n_group_lift_pct_points"] == 2
    assert comparison["groups_where_top_n_beat_pool"] == 1


def test_backtest_pipeline_keeps_full_pool_and_ranks_top_n(monkeypatch):
    from trading_assistant.backtesting import engine

    stamp = datetime(2026, 11, 20, 4, 0, tzinfo=timezone.utc)
    candidates = [
        _trade_candidate("A", stamp, 95),
        _trade_candidate("B", stamp, 90),
        _trade_candidate("C", stamp, 80),
    ]
    outcomes = {"A": 4.0, "B": 2.0, "C": -1.0}

    monkeypatch.setattr(engine, "generate_intraday_candidates", lambda *args, **kwargs: candidates)

    def fake_simulate(candidate, execution_candles, **kwargs):
        value = outcomes[candidate.symbol]
        return TradeResult(
            candidate=candidate, exit_time=stamp + timedelta(minutes=30),
            entry_fill=100, exit_fill=100 + value,
            gross_pnl_per_share=value, net_pnl_per_share=value,
            gross_return_pct=value, net_return_pct=value, exit_reason="test",
        )

    monkeypatch.setattr(engine, "simulate_candidate", fake_simulate)
    result = engine.run_strategy_backtests(
        mode="intraday", daily_by_symbol={}, hourly_by_symbol={},
        five_minute_by_symbol={}, one_minute_by_symbol={},
        nifty50_daily=(), nifty200_daily=(), start_date=stamp.date(),
        end_date=stamp.date(), top_n=2, selection_mode="top-n",
    )
    assert [item.symbol for item in result["selected_candidates"]["intraday"]] == ["A", "B"]
    assert len(result["qualified_candidates"]["intraday"]) == 3
    assert len(result["trades"]["intraday"]) == 2
    assert len(result["qualified_trades"]["intraday"]) == 3
    assert result["selection_comparison"]["intraday"]["top_n_lift_vs_qualified_pool_pct_points"] == 4 / 3


def _trade_candidate(symbol, signal_time, score):
    return TradeCandidate(
        strategy="intraday", symbol=symbol, signal_time=signal_time,
        confirmation_time=signal_time + timedelta(minutes=1),
        entry_time=signal_time + timedelta(minutes=2),
        reference_price=100, stop_price=95, target_price=107.5,
        score=score, risk_reward=1.5, regime="bullish", risk_multiplier=1,
        reasons=("test",), atr_value=2,
    )


def test_selection_comparison_excludes_open_marks_from_average_returns():
    stamp = datetime(2026, 11, 20, 4, 0, tzinfo=timezone.utc)
    completed = _trade("A", stamp, 2, 95)
    incomplete = _trade("B", stamp, 8, 90)
    incomplete = TradeResult(
        candidate=incomplete.candidate,
        exit_time=incomplete.exit_time,
        entry_fill=incomplete.entry_fill,
        exit_fill=incomplete.exit_fill,
        gross_pnl_per_share=incomplete.gross_pnl_per_share,
        net_pnl_per_share=incomplete.net_pnl_per_share,
        gross_return_pct=incomplete.gross_return_pct,
        net_return_pct=incomplete.net_return_pct,
        exit_reason="data_end_mark",
    )
    comparison = compare_top_selection([completed, incomplete], [completed, incomplete])
    assert comparison["selected_trades"] == 1
    assert comparison["qualified_trades"] == 1
    assert comparison["selected_open_at_data_end"] == 1
    assert comparison["qualified_open_at_data_end"] == 1
    assert comparison["top_n_average_net_return_pct"] == 2


def test_sequential_selection_holds_until_exit_then_takes_next_candidate():
    from trading_assistant.backtesting.engine import select_sequential_trades

    stamp = datetime(2026, 11, 20, 4, 0, tzinfo=timezone.utc)
    first = _trade("A", stamp, 2, 90)
    overlapping = _trade("B", stamp + timedelta(minutes=5), 3, 99)
    next_after_exit = _trade("C", stamp + timedelta(minutes=31), 1, 80)
    selected = select_sequential_trades([first, overlapping, next_after_exit])
    assert [trade.candidate.symbol for trade in selected] == ["A", "C"]


def test_sequential_selection_chooses_highest_score_for_simultaneous_entries():
    from trading_assistant.backtesting.engine import select_sequential_trades

    stamp = datetime(2026, 11, 20, 4, 0, tzinfo=timezone.utc)
    lower = _trade("LOWER", stamp, 2, 80)
    higher = _trade("HIGHER", stamp, 1, 95)
    selected = select_sequential_trades([lower, higher])
    assert [trade.candidate.symbol for trade in selected] == ["HIGHER"]


def test_sequential_selection_keeps_slot_blocked_for_open_mark_at_data_end():
    from trading_assistant.backtesting.engine import select_sequential_trades

    stamp = datetime(2026, 11, 20, 4, 0, tzinfo=timezone.utc)
    open_mark = _trade("OPEN", stamp, 2, 95)
    open_mark = TradeResult(
        candidate=open_mark.candidate, exit_time=open_mark.exit_time,
        entry_fill=open_mark.entry_fill, exit_fill=open_mark.exit_fill,
        gross_pnl_per_share=open_mark.gross_pnl_per_share,
        net_pnl_per_share=open_mark.net_pnl_per_share,
        gross_return_pct=open_mark.gross_return_pct,
        net_return_pct=open_mark.net_return_pct, exit_reason="data_end_mark",
    )
    later = _trade("LATER", stamp + timedelta(hours=2), 3, 99)
    selected = select_sequential_trades([open_mark, later])
    assert [trade.candidate.symbol for trade in selected] == ["OPEN"]


def test_backtest_pipeline_defaults_to_sequential_reinvestment(monkeypatch):
    from trading_assistant.backtesting import engine

    stamp = datetime(2026, 11, 20, 4, 0, tzinfo=timezone.utc)
    a = _trade_candidate("A", stamp, 90)
    b = _trade_candidate("B", stamp + timedelta(minutes=5), 99)
    c = _trade_candidate("C", stamp + timedelta(minutes=35), 80)
    candidates = [a, b, c]
    monkeypatch.setattr(engine, "generate_intraday_candidates", lambda *args, **kwargs: candidates)
    exit_times = {
        "A": stamp + timedelta(minutes=30),
        "B": stamp + timedelta(minutes=45),
        "C": stamp + timedelta(minutes=65),
    }

    def fake_simulate(candidate, execution_candles, **kwargs):
        return TradeResult(
            candidate=candidate, exit_time=exit_times[candidate.symbol],
            entry_fill=100, exit_fill=101, gross_pnl_per_share=1,
            net_pnl_per_share=0.8, gross_return_pct=1,
            net_return_pct=0.8, exit_reason="target",
        )

    monkeypatch.setattr(engine, "simulate_candidate", fake_simulate)
    result = engine.run_strategy_backtests(
        mode="intraday", daily_by_symbol={}, hourly_by_symbol={},
        five_minute_by_symbol={}, one_minute_by_symbol={},
        nifty50_daily=(), nifty200_daily=(), start_date=stamp.date(),
        end_date=stamp.date(),
    )

    assert result["selection_policy"] == "sequential"
    assert [item.symbol for item in result["selected_candidates"]["intraday"]] == ["A", "C"]
    assert len(result["qualified_candidates"]["intraday"]) == 3


def test_partial_exit_whole_share_rounding_for_paper_portfolio():
    from trading_assistant.backtesting.engine import _whole_share_exit_fill
    from trading_assistant.backtesting.models import ExitLeg, TradeResult

    stamp = datetime(2026, 11, 20, 4, 0, tzinfo=timezone.utc)
    candidate = _trade_candidate("A", stamp, 90)
    trade = TradeResult(
        candidate=candidate, exit_time=stamp + timedelta(minutes=10),
        entry_fill=100, exit_fill=103.5, gross_pnl_per_share=3.5,
        net_pnl_per_share=3.5, gross_return_pct=3.5, net_return_pct=3.5,
        exit_reason="partial_1r_then_atr_trailing_stop",
        exit_legs=(
            ExitLeg(0.5, stamp + timedelta(minutes=5), 105, 105, "partial_1r_target"),
            ExitLeg(0.5, stamp + timedelta(minutes=10), 102, 102, "atr_trailing_stop"),
        ),
        exit_policy="partial_1r_atr_trail",
    )
    # One share cannot be divided, so the whole share follows the final runner.
    assert _whole_share_exit_fill(trade, 1) == pytest.approx(102)
    # Two shares split one share into each tranche; three shares split 1 + 2.
    assert _whole_share_exit_fill(trade, 2) == pytest.approx(103.5)
    assert _whole_share_exit_fill(trade, 3) == pytest.approx(103.0)


def test_paper_portfolio_uses_runner_exit_when_one_share_cannot_scale_out():
    from trading_assistant.backtesting.engine import simulate_paper_portfolio
    from trading_assistant.backtesting.models import ExitLeg, TradeResult

    stamp = datetime(2026, 11, 20, 4, 0, tzinfo=timezone.utc)
    candidate = _trade_candidate("A", stamp, 90)
    trade = TradeResult(
        candidate=candidate, exit_time=stamp + timedelta(minutes=10),
        entry_fill=100, exit_fill=103.5, gross_pnl_per_share=3.5,
        net_pnl_per_share=3.5, gross_return_pct=3.5, net_return_pct=3.5,
        exit_reason="partial_1r_then_atr_trailing_stop",
        exit_legs=(
            ExitLeg(0.5, stamp + timedelta(minutes=5), 105, 105, "partial_1r_target"),
            ExitLeg(0.5, stamp + timedelta(minutes=10), 102, 102, "atr_trailing_stop"),
        ),
        exit_policy="partial_1r_atr_trail",
    )
    portfolio = simulate_paper_portfolio(
        [trade], starting_capital=1000, risk_per_trade_pct=0.5,
        fee_bps_per_side=0, slippage_bps_per_side=0,
    )
    assert portfolio["accepted_positions"] == 1
    assert portfolio["fills"][0].quantity == 1
    assert portfolio["fills"][0].exit_price == pytest.approx(102)
    assert portfolio["net_pnl"] == pytest.approx(2)


def test_paper_portfolio_allocates_partial_exit_across_two_whole_shares():
    from trading_assistant.backtesting.engine import simulate_paper_portfolio
    from trading_assistant.backtesting.models import ExitLeg, TradeResult

    stamp = datetime(2026, 11, 20, 4, 0, tzinfo=timezone.utc)
    candidate = _trade_candidate("A", stamp, 90)
    trade = TradeResult(
        candidate=candidate, exit_time=stamp + timedelta(minutes=10),
        entry_fill=100, exit_fill=103.5, gross_pnl_per_share=3.5,
        net_pnl_per_share=3.5, gross_return_pct=3.5, net_return_pct=3.5,
        exit_reason="partial_1r_then_atr_trailing_stop",
        exit_legs=(
            ExitLeg(0.5, stamp + timedelta(minutes=5), 105, 105, "partial_1r_target"),
            ExitLeg(0.5, stamp + timedelta(minutes=10), 102, 102, "atr_trailing_stop"),
        ),
        exit_policy="partial_1r_atr_trail",
    )
    portfolio = simulate_paper_portfolio(
        [trade], starting_capital=1000, risk_per_trade_pct=1.0,
        fee_bps_per_side=0, slippage_bps_per_side=0,
    )
    assert portfolio["accepted_positions"] == 1
    assert portfolio["fills"][0].quantity == 2
    assert portfolio["fills"][0].exit_price == pytest.approx(103.5)
    assert portfolio["net_pnl"] == pytest.approx(7.0)
