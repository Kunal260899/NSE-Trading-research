from trading_assistant.features.indicators import atr, ema, prior_rolling_extreme, relative_volume, rsi


def test_ema_uses_sma_seed_and_warmup_none():
    assert ema([1, 2, 3, 4], 3) == (None, None, 2.0, 3.0)


def test_rsi_is_100_for_rising_series_and_50_for_flat_series():
    rising = rsi([float(value) for value in range(20)], 14)
    flat = rsi([10.0] * 20, 14)
    assert rising[14] == 100.0
    assert flat[14] == 50.0


def test_atr_uses_true_range_and_wilder_smoothing():
    result = atr([11, 12, 13, 14], [9, 10, 11, 12], [10, 11, 12, 13], 2)
    assert result[0] is None
    assert result[1] == 2.0
    assert result[2] == 2.0
    assert result[3] == 2.0


def test_relative_volume_excludes_current_bar_from_baseline():
    assert relative_volume([10, 20, 30, 60], 3) == (None, None, None, 3.0)


def test_prior_high_excludes_current_bar():
    assert prior_rolling_extreme([2, 5, 3, 10], 3, highest=True) == (None, None, None, 5)
