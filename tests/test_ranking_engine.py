from datetime import datetime, timedelta, timezone

from trading_assistant.strategies.models import TradeCandidate
from trading_assistant.strategies.ranking import select_top_n


def candidate(symbol, score, when, strategy="intraday"):
    return TradeCandidate(
        strategy=strategy, symbol=symbol, signal_time=when,
        confirmation_time=when, entry_time=when,
        reference_price=100, stop_price=95, target_price=107.5,
        score=score, risk_reward=1.5, regime="bullish", risk_multiplier=1,
        reasons=("test",), atr_value=2,
    )


def test_select_top_n_ranks_per_confirmation_timestamp_and_strategy_and_deduplicates_symbols():
    t1 = datetime(2026, 11, 20, 4, 0, tzinfo=timezone.utc)
    t2 = datetime(2026, 11, 20, 4, 5, tzinfo=timezone.utc)
    rows = [
        candidate("ABC", 90, t1), candidate("DEF", 80, t1),
        candidate("ABC", 95, t1), candidate("GHI", 69, t1),
        candidate("JKL", 99, t2), candidate("MNO", 85, t1, "swing"),
    ]
    selected = select_top_n(rows, top_n=2, minimum_score=70)
    assert [(x.strategy, x.signal_time, x.symbol) for x in selected] == [
        ("intraday", t1, "ABC"), ("intraday", t1, "DEF"),
        ("intraday", t2, "JKL"), ("swing", t1, "MNO"),
    ]


def test_later_confirmation_does_not_compete_with_an_earlier_decision():
    signal = datetime(2026, 11, 20, 4, 0, tzinfo=timezone.utc)
    earlier_confirmation = signal + timedelta(minutes=1)
    later_confirmation = signal + timedelta(minutes=2)
    first = TradeCandidate(
        strategy="intraday", symbol="ABC", signal_time=signal,
        confirmation_time=earlier_confirmation, entry_time=earlier_confirmation,
        reference_price=100, stop_price=95, target_price=107.5,
        score=80, risk_reward=1.5, regime="bullish", risk_multiplier=1,
        reasons=("test",), atr_value=2,
    )
    second = TradeCandidate(
        strategy="intraday", symbol="DEF", signal_time=signal,
        confirmation_time=later_confirmation, entry_time=later_confirmation,
        reference_price=100, stop_price=95, target_price=107.5,
        score=95, risk_reward=1.5, regime="bullish", risk_multiplier=1,
        reasons=("test",), atr_value=2,
    )
    selected = select_top_n([first, second], top_n=1)
    assert [item.symbol for item in selected] == ["ABC", "DEF"]
