from datetime import datetime, timedelta, timezone

from trading_assistant.market.models import Candle
from trading_assistant.storage.candle_csv import load_candle_directory, load_candles_csv, save_candles_csv


def test_candle_csv_roundtrip_and_directory_merge(tmp_path):
    start = datetime(2026, 11, 20, 4, 0, tzinfo=timezone.utc)
    sample = [Candle("ABC", "NSE", 60, start, start + timedelta(minutes=1), 10, 11, 9, 10.5, 123, 0, "test")]
    path = save_candles_csv(tmp_path / "ABC.csv", sample)
    loaded = load_candles_csv(path)
    assert len(loaded) == 1
    assert loaded[0].close == 10.5
    assert load_candle_directory(tmp_path)["ABC"][0].volume == 123
