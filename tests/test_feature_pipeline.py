from datetime import datetime, timedelta, timezone

import pytest

from trading_assistant.features.feature_pipeline import compute_features, session_vwap
from trading_assistant.market.models import Candle


def make_candle(index: int, close: float, *, volume: int = 100, day: int = 1, symbol: str = "ABC") -> Candle:
    start = datetime(2026, 1, day, 3, 45, tzinfo=timezone.utc) + timedelta(minutes=index)
    return Candle(
        symbol=symbol,
        exchange="NSE",
        timeframe_seconds=60,
        start_time=start,
        end_time=start + timedelta(minutes=1),
        open=close - 0.5,
        high=close + 1,
        low=close - 1,
        close=close,
        volume=volume,
        tick_count=3,
        provider="test",
    )


def test_feature_pipeline_exposes_warmup_and_causal_breakout_features():
    candles = [make_candle(i, 100 + i) for i in range(25)]
    features = compute_features(candles)
    assert len(features) == 25
    assert features[7].ema_9 is None
    assert features[8].ema_9 is not None
    assert features[19].ema_20 is not None
    assert features[19].prior_high_20 is None
    assert features[20].prior_high_20 == 120
    assert features[20].relative_volume_20 == 1.0
    assert features[-1].rsi_14 == 100.0


def test_vwap_resets_on_local_exchange_date():
    first = make_candle(0, 100, volume=100, day=1)
    second = make_candle(1, 110, volume=100, day=1)
    next_day = make_candle(0, 200, volume=100, day=2)
    values = session_vwap([first, second, next_day])
    assert values[0] == pytest.approx(100.0)
    assert values[1] == pytest.approx(105.0)
    assert values[2] == pytest.approx(200.0)


def test_feature_pipeline_rejects_non_chronological_candles():
    with pytest.raises(ValueError, match="chronological"):
        compute_features([make_candle(1, 101), make_candle(0, 100)])


def test_relative_strength_is_stock_return_minus_benchmark_return():
    stock = [make_candle(i, 100 + i, symbol="ABC") for i in range(22)]
    benchmark = [make_candle(i, 100 + (i * 0.5), symbol="NIFTY200") for i in range(22)]
    features = compute_features(stock, benchmark_candles=benchmark)
    expected = (121 / 101) - (110.5 / 100.5)
    assert features[-1].relative_strength_20 == pytest.approx(expected)


def test_relative_strength_aligns_benchmark_by_asof_not_exact_timestamp():
    from datetime import datetime, timedelta, timezone
    from trading_assistant.features import compute_features
    from trading_assistant.market.models import Candle

    def series(symbol, offset_minutes, growth):
        out = []
        for i in range(40):
            start = datetime(2026, 1, 1, 0, 0, tzinfo=timezone.utc) + timedelta(days=i, minutes=offset_minutes)
            close = 100 * (1 + growth) ** i
            out.append(Candle(symbol, "NSE", 86400, start, start + timedelta(days=1),
                              close, close * 1.01, close * 0.99, close, 1000, 0, "t"))
        return out
    stock = series("ABC", 0, 0.01)
    index = series("NIFTY200", 90, 0.002)   # stamped 90 minutes later: exact-match would give None
    features = compute_features(stock, benchmark_candles=index)
    assert features[-1].relative_strength_20 is not None
    assert features[-1].relative_strength_20 > 0
