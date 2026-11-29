from __future__ import annotations

from collections.abc import Sequence
from math import isfinite


def _validate_period(period: int) -> None:
    if not isinstance(period, int) or period <= 0:
        raise ValueError("period must be a positive integer")


def ema(values: Sequence[float], period: int) -> tuple[float | None, ...]:
    """Exponential moving average, seeded with the first period's SMA.

    Values before the seed window are None. This makes indicator warm-up
    explicit and avoids treating an incompletely initialized EMA as a signal.
    """
    _validate_period(period)
    result: list[float | None] = [None] * len(values)
    if len(values) < period:
        return tuple(result)
    if any(not isfinite(float(value)) for value in values):
        raise ValueError("indicator inputs must be finite numbers")

    seed = sum(float(value) for value in values[:period]) / period
    result[period - 1] = seed
    alpha = 2.0 / (period + 1.0)
    previous = seed
    for index in range(period, len(values)):
        previous = (float(values[index]) * alpha) + (previous * (1.0 - alpha))
        result[index] = previous
    return tuple(result)


def rsi(values: Sequence[float], period: int = 14) -> tuple[float | None, ...]:
    """Wilder RSI. First value appears after `period` price changes."""
    _validate_period(period)
    result: list[float | None] = [None] * len(values)
    if len(values) <= period:
        return tuple(result)
    if any(not isfinite(float(value)) for value in values):
        raise ValueError("indicator inputs must be finite numbers")

    gains: list[float] = []
    losses: list[float] = []
    for previous, current in zip(values, values[1:]):
        change = float(current) - float(previous)
        gains.append(max(change, 0.0))
        losses.append(max(-change, 0.0))

    average_gain = sum(gains[:period]) / period
    average_loss = sum(losses[:period]) / period

    def value(gain: float, loss: float) -> float:
        if loss == 0:
            return 50.0 if gain == 0 else 100.0
        if gain == 0:
            return 0.0
        relative_strength = gain / loss
        return 100.0 - (100.0 / (1.0 + relative_strength))

    result[period] = value(average_gain, average_loss)
    for change_index in range(period, len(gains)):
        average_gain = (
            average_gain * (period - 1) + gains[change_index]
        ) / period
        average_loss = (
            average_loss * (period - 1) + losses[change_index]
        ) / period
        result[change_index + 1] = value(average_gain, average_loss)
    return tuple(result)


def true_range(
    highs: Sequence[float], lows: Sequence[float], closes: Sequence[float]
) -> tuple[float, ...]:
    if not (len(highs) == len(lows) == len(closes)):
        raise ValueError("highs, lows and closes must have equal lengths")
    ranges: list[float] = []
    for index, (high, low) in enumerate(zip(highs, lows)):
        if high < low:
            raise ValueError("high cannot be below low")
        previous_close = float(closes[index - 1]) if index else float(closes[index])
        ranges.append(
            max(
                float(high) - float(low),
                abs(float(high) - previous_close),
                abs(float(low) - previous_close),
            )
        )
    return tuple(ranges)


def atr(
    highs: Sequence[float],
    lows: Sequence[float],
    closes: Sequence[float],
    period: int = 14,
) -> tuple[float | None, ...]:
    """Wilder ATR, seeded by the SMA of the first `period` true ranges."""
    _validate_period(period)
    ranges = true_range(highs, lows, closes)
    result: list[float | None] = [None] * len(ranges)
    if len(ranges) < period:
        return tuple(result)
    previous = sum(ranges[:period]) / period
    result[period - 1] = previous
    for index in range(period, len(ranges)):
        previous = ((previous * (period - 1)) + ranges[index]) / period
        result[index] = previous
    return tuple(result)


def rolling_mean(values: Sequence[float], period: int) -> tuple[float | None, ...]:
    """Trailing mean including the current value."""
    _validate_period(period)
    result: list[float | None] = [None] * len(values)
    running = 0.0
    for index, value in enumerate(values):
        running += float(value)
        if index >= period:
            running -= float(values[index - period])
        if index >= period - 1:
            result[index] = running / period
    return tuple(result)


def relative_volume(
    volumes: Sequence[float], lookback: int = 20
) -> tuple[float | None, ...]:
    """Current volume divided by the mean of the preceding bars.

    The current bar is deliberately excluded from its own baseline. For
    intraday use this is a rolling-bar baseline, not yet a same-time-of-day
    seasonal volume baseline.
    """
    _validate_period(lookback)
    result: list[float | None] = [None] * len(volumes)
    for index in range(lookback, len(volumes)):
        baseline = sum(float(value) for value in volumes[index - lookback:index]) / lookback
        if baseline > 0:
            result[index] = float(volumes[index]) / baseline
    return tuple(result)


def prior_rolling_extreme(
    values: Sequence[float], lookback: int, *, highest: bool
) -> tuple[float | None, ...]:
    """Prior-window high/low, excluding the current bar (no look-ahead)."""
    _validate_period(lookback)
    result: list[float | None] = [None] * len(values)
    for index in range(lookback, len(values)):
        window = values[index - lookback:index]
        result[index] = max(window) if highest else min(window)
    return tuple(result)
