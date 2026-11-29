from datetime import datetime, timedelta, timezone

from trading_assistant.features.market_regime import Regime, classify_market_regime
from trading_assistant.market.models import Candle


def series(symbol: str, *, rising: bool, count: int = 60) -> list[Candle]:
    result = []
    for index in range(count):
        close = 100 + index if rising else 200 - index
        start = datetime(2026, 1, 1, tzinfo=timezone.utc) + timedelta(days=index)
        result.append(Candle(symbol, "NSE", 86400, start, start + timedelta(days=1), close - 1, close + 1, close - 2, close, 1000, 10, "test"))
    return result


def test_both_benchmarks_bullish_allow_full_risk():
    snapshot = classify_market_regime(series("NIFTY50", rising=True), series("NIFTY200", rising=True))
    assert snapshot.regime == Regime.BULLISH
    assert snapshot.allow_new_long_entries is True
    assert snapshot.risk_multiplier == 1.0


def test_any_bearish_benchmark_blocks_new_longs():
    snapshot = classify_market_regime(series("NIFTY50", rising=True), series("NIFTY200", rising=False))
    assert snapshot.regime == Regime.BEARISH
    assert snapshot.allow_new_long_entries is False
    assert snapshot.risk_multiplier == 0.0


def test_missing_warmup_history_fails_closed():
    snapshot = classify_market_regime(series("NIFTY50", rising=True, count=30), series("NIFTY200", rising=True))
    assert snapshot.regime == Regime.UNKNOWN
    assert snapshot.allow_new_long_entries is False
