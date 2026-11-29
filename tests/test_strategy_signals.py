import math
import random
from datetime import datetime, timedelta, time, timezone
from zoneinfo import ZoneInfo

from trading_assistant.market.models import Candle
from trading_assistant.strategies.intraday import generate_intraday_candidates
from trading_assistant.strategies.swing import generate_swing_candidates


def daily_benchmarks(start_date=datetime(2026, 9, 1, 18, 30, tzinfo=timezone.utc), count=70):
    nifty50, nifty200 = [], []
    for index in range(count):
        start = start_date + timedelta(days=index)
        end = start + timedelta(days=1)
        close50 = 100 + index * 0.4
        close200 = 98 + index * 0.38
        nifty50.append(Candle("NIFTY50", "NSE", 86400, start, end,
                              close50 - .5, close50 + .5, close50 - 1, close50,
                              100_000, 0, "test"))
        nifty200.append(Candle("NIFTY200", "NSE", 86400, start, end,
                               close200 - .5, close200 + .5, close200 - 1, close200,
                               200_000, 0, "test"))
    return nifty50, nifty200


def test_intraday_engine_generates_candidate_only_after_completed_confirmation():
    random.seed(0)
    closes = [100.0]
    for _ in range(49):
        closes.append(closes[-1] + random.choice([-.25, -.15, -.05, .05, .15, .25]))
    breakout_price = max(value + .04 for value in closes[-20:]) + .08
    closes.append(breakout_price)

    start = datetime(2026, 11, 20, 3, 45, tzinfo=timezone.utc)
    five_minute = []
    for index, close in enumerate(closes):
        candle_start = start + timedelta(minutes=index * 5)
        five_minute.append(Candle(
            "ABC", "NSE", 300, candle_start, candle_start + timedelta(minutes=5),
            close - .01, close + .04, close - .04, close,
            40_000 if index == 50 else 20_000, 0, "test",
        ))

    signal_end = five_minute[-1].end_time
    one_minute = [
        Candle("ABC", "NSE", 60, signal_end, signal_end + timedelta(minutes=1),
               breakout_price + .01, breakout_price + .08, breakout_price,
               breakout_price + .06, 1000, 0, "test"),
        Candle("ABC", "NSE", 60, signal_end + timedelta(minutes=1), signal_end + timedelta(minutes=2),
               breakout_price + .10, breakout_price + .20, breakout_price + .08,
               breakout_price + .15, 1000, 0, "test"),
        Candle("ABC", "NSE", 60, signal_end + timedelta(minutes=2), signal_end + timedelta(minutes=3),
               breakout_price + .15, breakout_price + .25, breakout_price + .12,
               breakout_price + .20, 1000, 0, "test"),
    ]
    nifty50, nifty200 = daily_benchmarks()
    candidates = generate_intraday_candidates(
        {"ABC": five_minute}, {"ABC": one_minute}, nifty50, nifty200
    )
    assert len(candidates) == 1
    candidate = candidates[0]
    assert candidate.strategy == "intraday"
    assert candidate.signal_time == signal_end
    assert candidate.confirmation_time == one_minute[0].end_time
    assert candidate.entry_time == one_minute[1].start_time
    assert candidate.score >= 70

    # The optional cutoff is applied to the expected entry time in IST, not
    # to the earlier five-minute signal timestamp.
    blocked_by_cutoff = generate_intraday_candidates(
        {"ABC": five_minute}, {"ABC": one_minute}, nifty50, nifty200,
        entry_cutoff_time=time(0, 0),
    )
    assert blocked_by_cutoff == ()


def test_swing_engine_uses_completed_daily_signal_and_next_session_hourly_confirmation():
    zone = ZoneInfo("Asia/Kolkata")
    day = datetime(2025, 12, 1, tzinfo=zone).date()
    session_dates = []
    while len(session_dates) < 235:
        if day.weekday() < 5:
            session_dates.append(day)
        day += timedelta(days=1)

    daily, nifty50, nifty200 = [], [], []
    for index, session in enumerate(session_dates):
        start = datetime.combine(session, time(0, 0), tzinfo=zone)
        end = start + timedelta(days=1)
        close = 100 + index * .15 + 2 * math.sin(index * .9)
        daily.append(Candle(
            "ABC", "NSE", 86400, start, end, close - .25, close + 1,
            close - 1, close, 3000 if index == 233 else 1500, 0, "test",
        ))
        for output, symbol, slope, volume in (
            (nifty50, "NIFTY50", .13, 100_000),
            (nifty200, "NIFTY200", .07, 200_000),
        ):
            benchmark_close = 100 + index * slope
            output.append(Candle(
                symbol, "NSE", 86400, start, end, benchmark_close - .2,
                benchmark_close + .3, benchmark_close - .5, benchmark_close,
                volume, 0, "test",
            ))

    hourly = []
    for session in session_dates[201:]:
        previous_close = daily[session_dates.index(session) - 1].close
        for hour in (9, 10, 11):
            start = datetime.combine(session, time(hour, 15), tzinfo=zone)
            open_price = previous_close - .5 if hour == 9 else previous_close + .5
            close = previous_close + .6 if hour == 9 else open_price + .1
            hourly.append(Candle(
                "ABC", "NSE", 3600, start, start + timedelta(hours=1),
                open_price, max(open_price, close) + .1,
                min(open_price, close) - .1, close, 1000, 0, "test",
            ))

    candidates = generate_swing_candidates(
        {"ABC": daily}, {"ABC": hourly}, nifty50, nifty200
    )
    assert len(candidates) == 1
    candidate = candidates[0]
    assert candidate.strategy == "swing"
    assert candidate.signal_time.hour == 15 and candidate.signal_time.minute == 30
    assert candidate.confirmation_time == candidate.entry_time
    assert candidate.regime == "bullish"
    assert candidate.score >= 70

    # If the immediate next trading session has no hourly candles, the engine
    # must not jump ahead and pretend a later session was the confirmation.
    following_session = session_dates[234]
    later_hourly_only = [
        candle for candle in hourly
        if candle.start_time.astimezone(zone).date() != following_session
    ]
    missing_next_session = generate_swing_candidates(
        {"ABC": daily}, {"ABC": later_hourly_only}, nifty50, nifty200
    )
    assert missing_next_session == ()


def test_pullback_intraday_engine_waits_for_controlled_pullback_and_confirmation():
    from trading_assistant.strategies.intraday_pullback import generate_intraday_pullback_candidates

    start = datetime(2026, 11, 20, 3, 45, tzinfo=timezone.utc)
    five_minute = []
    count = 60
    for index in range(count):
        close = 100 + 0.035 * index + 0.35 * math.sin(index * 0.55)
        if index == count - 4:
            close -= 0.30
        elif index == count - 3:
            close -= 0.50
        elif index == count - 2:
            close -= 0.15
        elif index == count - 1:
            close -= 0.18
        open_price = close - 0.04 if index == count - 1 else close + 0.02
        high = max(open_price, close) + 0.12
        low = min(open_price, close) - 0.12
        candle_start = start + timedelta(minutes=index * 5)
        five_minute.append(Candle(
            "ABC", "NSE", 300, candle_start, candle_start + timedelta(minutes=5),
            open_price, high, low, close, 60_000 if index == count - 1 else 20_000,
            1, "test",
        ))

    signal_end = five_minute[-1].end_time
    signal_close = five_minute[-1].close
    one_minute = [
        # Last minute of the completed 5-minute signal candle.
        Candle("ABC", "NSE", 60, signal_end - timedelta(minutes=1), signal_end,
               signal_close - 0.10, signal_close - 0.02, signal_close - 0.14,
               signal_close - 0.04, 500, 0, "test"),
        # 1-minute recovery confirms only after the 5-minute signal is known.
        Candle("ABC", "NSE", 60, signal_end, signal_end + timedelta(minutes=1),
               signal_close + 0.02, signal_close + 0.12, signal_close + 0.01,
               signal_close + 0.08, 1500, 0, "test"),
        # Entry is the next minute's open, not the confirmation candle's past open.
        Candle("ABC", "NSE", 60, signal_end + timedelta(minutes=1), signal_end + timedelta(minutes=2),
               signal_close + 0.10, signal_close + 0.20, signal_close + 0.08,
               signal_close + 0.12, 1000, 0, "test"),
        Candle("ABC", "NSE", 60, signal_end + timedelta(minutes=2), signal_end + timedelta(minutes=3),
               signal_close + 0.12, signal_close + 0.24, signal_close + 0.10,
               signal_close + 0.20, 1000, 0, "test"),
    ]
    nifty50, nifty200 = daily_benchmarks()
    candidates = generate_intraday_pullback_candidates(
        {"ABC": five_minute}, {"ABC": one_minute}, nifty50, nifty200,
    )
    assert len(candidates) == 1
    candidate = candidates[0]
    assert candidate.strategy == "intraday"
    assert candidate.setup_variant == "pullback_momentum"
    assert candidate.signal_time == signal_end
    assert candidate.confirmation_time == one_minute[1].end_time
    assert candidate.entry_time == one_minute[2].start_time
    assert candidate.stop_price < candidate.reference_price < candidate.target_price
    assert candidate.risk_reward >= 1.5
    assert any("controlled pullback" in reason.lower() for reason in candidate.reasons)

    # A 2.0x relative-volume floor is met by the synthetic 3.0x signal bar.
    assert generate_intraday_pullback_candidates(
        {"ABC": five_minute}, {"ABC": one_minute}, nifty50, nifty200,
        relative_volume_min=4.0,
    ) == ()
    # The entry cutoff is checked against the next-minute entry time in IST.
    assert generate_intraday_pullback_candidates(
        {"ABC": five_minute}, {"ABC": one_minute}, nifty50, nifty200,
        entry_cutoff_time=time(14, 16),
    ) == ()


def test_pullback_intraday_engine_requires_one_minute_recovery_confirmation():
    from trading_assistant.strategies.intraday_pullback import generate_intraday_pullback_candidates

    start = datetime(2026, 11, 20, 3, 45, tzinfo=timezone.utc)
    five_minute = []
    count = 60
    for index in range(count):
        close = 100 + 0.035 * index + 0.35 * math.sin(index * 0.55)
        if index == count - 4:
            close -= 0.30
        elif index == count - 3:
            close -= 0.50
        elif index == count - 2:
            close -= 0.15
        elif index == count - 1:
            close -= 0.18
        open_price = close - 0.04 if index == count - 1 else close + 0.02
        candle_start = start + timedelta(minutes=index * 5)
        five_minute.append(Candle(
            "ABC", "NSE", 300, candle_start, candle_start + timedelta(minutes=5),
            open_price, max(open_price, close) + 0.12,
            min(open_price, close) - 0.12, close,
            60_000 if index == count - 1 else 20_000, 1, "test",
        ))
    signal_end = five_minute[-1].end_time
    signal_close = five_minute[-1].close
    one_minute = [
        Candle("ABC", "NSE", 60, signal_end - timedelta(minutes=1), signal_end,
               signal_close - 0.10, signal_close + 0.10, signal_close - 0.14,
               signal_close - 0.04, 500, 0, "test"),
        Candle("ABC", "NSE", 60, signal_end, signal_end + timedelta(minutes=1),
               signal_close + 0.02, signal_close + 0.12, signal_close + 0.01,
               signal_close + 0.03, 1500, 0, "test"),
        Candle("ABC", "NSE", 60, signal_end + timedelta(minutes=1), signal_end + timedelta(minutes=2),
               signal_close + 0.02, signal_close + 0.10, signal_close - 0.02,
               signal_close + 0.01, 1000, 0, "test"),
        Candle("ABC", "NSE", 60, signal_end + timedelta(minutes=2), signal_end + timedelta(minutes=3),
               signal_close + 0.01, signal_close + 0.08, signal_close - 0.03,
               signal_close + 0.02, 1000, 0, "test"),
    ]
    nifty50, nifty200 = daily_benchmarks()
    candidates = generate_intraday_pullback_candidates(
        {"ABC": five_minute}, {"ABC": one_minute}, nifty50, nifty200,
    )
    assert candidates == ()


def test_safe_ratio_reward_never_loses_signals_to_float_rounding():
    import random
    from trading_assistant.strategies.common import safe_ratio_reward
    rng = random.Random(1)
    for _ in range(5000):
        entry = rng.uniform(50, 3000)
        stop = entry * (1 - rng.uniform(0.002, 0.03))
        target, rr = safe_ratio_reward(entry, stop, 1.5)
        assert rr >= 1.5 and target > entry
