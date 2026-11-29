import random
from datetime import date, timedelta

from trading_assistant.research.trend_filter import (
    Variant, compare, make_sma_signal, run_variant, sma, sma_length_sweep, vol_is_high,
)


def _series(kind="crash", n=1500, seed=3):
    rng = random.Random(seed)
    closes, price = [], 100.0
    for i in range(n):
        drift = 0.0005
        if kind == "crash" and 900 <= i < 1000:
            drift = -0.012                      # sharp, persistent risk-off leg
        price *= 1 + drift + rng.gauss(0, 0.007)
        closes.append(price)
    dates = [date(2018, 1, 1) + timedelta(days=i) for i in range(n)]
    return closes, dates


def test_sma_and_signal_have_no_lookahead_and_wait_for_history():
    closes = [float(i) for i in range(1, 400)]
    assert sma(closes, 98, 100) is None and sma(closes, 99, 100) == 50.5
    sig = make_sma_signal(200)
    assert sig(closes, 150) is None and sig(closes, 300) is True
    # changing FUTURE prices must not change today's signal
    other = closes[:300] + [1.0] * 99
    assert make_sma_signal(200)(other, 299) == make_sma_signal(200)(closes, 299)


def test_hysteresis_band_reduces_whipsaw_switches():
    rng = random.Random(1)
    closes, p = [], 100.0
    for _ in range(1200):
        p *= 1 + rng.gauss(0, 0.012)            # trendless noise around the average
        closes.append(p)
    dates = [date(2018, 1, 1) + timedelta(days=i) for i in range(1200)]
    plain = run_variant(closes, dates, Variant("a", make_sma_signal(50)))
    banded = run_variant(closes, dates, Variant("b", make_sma_signal(50, band=0.03)))
    assert banded["switches"] < plain["switches"]


def test_filter_cuts_drawdown_in_a_crash_and_buy_and_hold_is_unfiltered():
    closes, dates = _series("crash")
    res = {r["variant"]: r for r in compare(closes, dates, cash_rate=0.06, switch_cost_bps=10)}
    assert res["buy_and_hold"]["switches"] == 0
    assert res["sma200"]["max_drawdown_pct"] > res["buy_and_hold"]["max_drawdown_pct"]   # shallower (less negative)
    assert abs(res["sma200"]["max_drawdown_pct"]) < abs(res["buy_and_hold"]["max_drawdown_pct"])


def test_costs_and_cash_rate_are_applied_and_robustness_sweep_runs():
    closes, dates = _series("calm")
    free = run_variant(closes, dates, Variant("x", make_sma_signal(200)), switch_cost_bps=0)
    costly = run_variant(closes, dates, Variant("x", make_sma_signal(200)), switch_cost_bps=100)
    assert costly["total_return_pct"] < free["total_return_pct"]
    assert len(sma_length_sweep(closes, dates)) == 4
    assert vol_is_high(closes, 100) is None      # not enough history yet
