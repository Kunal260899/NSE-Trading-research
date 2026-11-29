"""Does a trend / volatility filter with a cash fallback cut drawdowns, and what does it cost?

Index-level test on daily closes. Signals use the close of day t and are applied from the NEXT
day (no lookahead). When "out", capital earns a configurable cash rate. Each switch pays a
configurable cost. Parameters are standard textbook values, deliberately NOT optimised; the SMA
length sweep exists to check that results sit on a plateau rather than a lucky spike.
Caveats: a price index excludes dividends (understates buy-and-hold by roughly 1%/yr) and taxes
on switching are ignored; both matter in practice.
"""
from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from math import sqrt
from statistics import mean, pstdev

TRADING_DAYS = 252


@dataclass(frozen=True)
class Variant:
    name: str
    signal: Callable[[Sequence[float], int], bool | None]   # None = not enough history (stay out)
    fixed_weight: float | None = None   # static index/cash mix, rebalanced daily (no timing at all)


def sma(closes: Sequence[float], i: int, n: int) -> float | None:
    return sum(closes[i - n + 1:i + 1]) / n if i >= n - 1 else None


def realized_vol(closes: Sequence[float], i: int, n: int = 20) -> float | None:
    if i < n:
        return None
    rets = [closes[j] / closes[j - 1] - 1.0 for j in range(i - n + 1, i + 1)]
    return pstdev(rets) * sqrt(TRADING_DAYS)


def vol_is_high(closes: Sequence[float], i: int, window: int = 20, lookback: int = 252, pct: float = 0.8) -> bool | None:
    """Current 20-day vol above its own trailing 1-year 80th percentile (causal)."""
    now = realized_vol(closes, i, window)
    if now is None or i < lookback + window:
        return None
    hist = sorted(v for j in range(i - lookback, i) if (v := realized_vol(closes, j, window)) is not None)
    return now > hist[int(pct * (len(hist) - 1))]


def make_sma_signal(n: int, band: float = 0.0, state: dict | None = None):
    """In when close > SMA*(1+band); once in, stay until close < SMA*(1-band) (hysteresis cuts whipsaws)."""
    memory = state if state is not None else {"in": False}

    def signal(closes, i):
        m = sma(closes, i, n)
        if m is None:
            return None
        if memory["in"]:
            memory["in"] = closes[i] >= m * (1 - band)
        else:
            memory["in"] = closes[i] > m * (1 + band)
        return memory["in"]
    return signal


def make_monthly_sma_signal(n: int, month_end: set[int], band: float = 0.0):
    """Like make_sma_signal but the decision is only revisited on the last trading day of each month.

    Far fewer switches (so far lower costs and taxes). Whether a day is the month's last trading day is
    known from the calendar in advance; no future prices are used.
    """
    memory = {"in": False, "init": False}

    def signal(closes, i):
        m = sma(closes, i, n)
        if m is None:
            return None
        if i in month_end or not memory["init"]:
            memory["init"] = True
            if memory["in"]:
                memory["in"] = closes[i] >= m * (1 - band)
            else:
                memory["in"] = closes[i] > m * (1 + band)
        return memory["in"]
    return signal


def month_end_indices(dates: Sequence) -> set[int]:
    return {i for i in range(len(dates) - 1) if dates[i].month != dates[i + 1].month}


def month_check_indices(dates: Sequence, days_before_month_end: int = 0) -> set[int]:
    """Index of the trading day `days_before_month_end` sessions before each month's last session."""
    last_by_month: dict[tuple[int, int], int] = {}
    for i, d in enumerate(dates):
        last_by_month[(d.year, d.month)] = i
    first_by_month: dict[tuple[int, int], int] = {}
    for i, d in enumerate(dates):
        first_by_month.setdefault((d.year, d.month), i)
    out = set()
    for key, last in last_by_month.items():
        pick = last - days_before_month_end
        if pick >= first_by_month[key] and key != max(last_by_month):   # skip the still-open final month
            out.add(pick)
    return out


def default_variants(dates: Sequence | None = None) -> list[Variant]:
    def mom12(closes, i):
        return None if i < 252 else closes[i] > closes[i - 252]

    def combined(closes, i, _sig=make_sma_signal(200)):
        trend = _sig(closes, i)
        high_vol = vol_is_high(closes, i)
        if trend is None or high_vol is None:
            return None
        return trend and not high_vol

    def vol_only(closes, i):
        high = vol_is_high(closes, i)
        return None if high is None else not high

    return [
        Variant("buy_and_hold", lambda c, i: True),
        Variant("sma200", make_sma_signal(200)),
        Variant("sma200_band1pct", make_sma_signal(200, band=0.01)),
        Variant("abs_momentum_12m", mom12),
        Variant("vol_filter_only", vol_only),
        Variant("sma200_and_vol", combined),
        Variant("blend_70_30", lambda c, i: True, fixed_weight=0.7),
        Variant("blend_60_40", lambda c, i: True, fixed_weight=0.6),
        Variant("blend_50_50", lambda c, i: True, fixed_weight=0.5),
    ] + ([] if dates is None else [
        Variant("sma200_monthly", make_monthly_sma_signal(200, month_end_indices(dates))),
        Variant("sma200_monthly_band", make_monthly_sma_signal(200, month_end_indices(dates), band=0.01)),
    ])


def run_variant(closes: Sequence[float], dates: Sequence, variant: Variant, *, cash_rate: float = 0.06,
                switch_cost_bps: float = 10.0, warmup: int = 273, end: int | None = None) -> dict:
    """Common evaluation window starts after `warmup` bars so every variant is compared like for like."""
    daily_cash = (1 + cash_rate) ** (1 / TRADING_DAYS) - 1
    equity, curve, position, switches, stints = 1.0, [1.0], True, 0, []
    stint_start = None
    stop = len(closes) - 1 if end is None else min(end, len(closes) - 1)
    for i in range(warmup, stop):
        if variant.fixed_weight is not None:
            w = variant.fixed_weight
            equity *= 1 + w * (closes[i + 1] / closes[i] - 1.0) + (1 - w) * daily_cash
            curve.append(equity)
            continue
        want = variant.signal(closes, i)
        want = bool(want)                       # unknown history => stay out
        if variant.name == "buy_and_hold":
            want = True
        if i == warmup:
            position = want                     # initial allocation is free
        elif want != position:
            equity *= 1 - switch_cost_bps / 10_000.0
            switches += 1
            if want:
                stint_start = i
            elif stint_start is not None:
                stints.append(i - stint_start)
                stint_start = None
            position = want
        ret = closes[i + 1] / closes[i] - 1.0
        equity *= 1 + (ret if position else daily_cash)
        curve.append(equity)
    n_days = len(curve) - 1
    years = n_days / TRADING_DAYS
    peak, worst = 0.0, 0.0
    for v in curve:
        peak = max(peak, v)
        worst = min(worst, v / peak - 1)
    daily = [curve[k + 1] / curve[k] - 1 for k in range(n_days)]
    excess = [d - daily_cash for d in daily]
    sharpe = (mean(excess) / pstdev(excess) * sqrt(TRADING_DAYS)) if pstdev(excess) > 0 else None
    in_market = None
    cagr = (curve[-1] ** (1 / years) - 1) * 100 if years > 0 else 0.0
    by_year: dict[int, list[float]] = {}
    for k, d in enumerate(dates[warmup + 1:warmup + 1 + n_days]):
        by_year.setdefault(d.year, []).append(daily[k])
    yearly = {y: (_compound(v) - 1) * 100 for y, v in by_year.items()}
    return {"variant": variant.name, "years": years, "total_return_pct": (curve[-1] - 1) * 100, "cagr_pct": cagr,
            "max_drawdown_pct": worst * 100, "sharpe": sharpe, "calmar": (cagr / abs(worst * 100)) if worst else None,
            "switches": switches, "short_stints_under_20d": sum(1 for s in stints if s < 20),
            "ann_vol_pct": pstdev(daily) * sqrt(TRADING_DAYS) * 100 if len(daily) > 1 else None,
            "yearly_pct": yearly, "curve": curve}


def _compound(values: Sequence[float]) -> float:
    out = 1.0
    for v in values:
        out *= 1 + v
    return out


def sma_length_sweep(closes, dates, lengths=(100, 150, 200, 250), **kw) -> list[dict]:
    """Robustness check: results should be similar across nearby lengths (a plateau), not a spike."""
    rows = []
    for n in lengths:
        r = run_variant(closes, dates, Variant(f"sma{n}", make_sma_signal(n)), **kw)
        rows.append({k: r[k] for k in ("variant", "cagr_pct", "max_drawdown_pct", "sharpe", "switches")})
    return rows


def compare(closes, dates, **kw) -> list[dict]:
    return [run_variant(closes, dates, v, **kw) for v in default_variants(dates)]


def _brief(r: dict) -> dict:
    return {k: r[k] for k in ("cagr_pct", "max_drawdown_pct", "sharpe", "switches")}


def monthly_robustness(closes, dates, *, lengths=(150, 175, 200, 225, 250), bands=(0.0, 0.01, 0.02),
                       offsets=range(20), split_year: int = 2017, **kw) -> dict:
    """Is the month-end filter robust, or did we get lucky with one length / one check day / one era?"""
    sweep = []
    for n in lengths:
        for b in bands:
            ends = month_end_indices(dates)
            r = run_variant(closes, dates, Variant(f"m{n}b{b}", make_monthly_sma_signal(n, ends, band=b)), **kw)
            sweep.append({"length": n, "band": b, **_brief(r)})
    by_offset = []
    for off in offsets:
        checks = month_check_indices(dates, off)
        r = run_variant(closes, dates, Variant(f"off{off}", make_monthly_sma_signal(200, checks)), **kw)
        by_offset.append({"days_before_month_end": off, **_brief(r)})
    split_idx = next((i for i, d in enumerate(dates) if d.year >= split_year), len(dates) - 1)
    halves = []
    for label, start, end in (("early", 273, split_idx), ("late", split_idx, None)):
        bh = run_variant(closes, dates, Variant("buy_and_hold", lambda c, i: True), **{**kw, "warmup": start, "end": end})
        mo = run_variant(closes, dates, Variant("monthly", make_monthly_sma_signal(200, month_end_indices(dates))),
                         **{**kw, "warmup": start, "end": end})
        halves.append({"period": label, "years": bh["years"], "buy_hold": _brief(bh), "monthly_sma200": _brief(mo)})
    return {"sweep": sweep, "by_check_day": by_offset, "halves": halves}


def signal_now(closes, dates, n: int = 200, band: float = 0.0) -> dict:
    """Where does the month-end SMA rule stand today, and what did it decide at the last month end?"""
    ends = sorted(month_end_indices(dates))
    sig = make_monthly_sma_signal(n, set(ends), band=band)
    state = None
    for i in range(max(n, 273), len(closes)):
        state = sig(closes, i)
    last_check = next((i for i in reversed(ends)), None)
    m = sma(closes, len(closes) - 1, n)
    return {"as_of": dates[-1], "close": closes[-1], "sma": m, "pct_vs_sma": (closes[-1] / m - 1) * 100,
            "position_now": "IN (invested)" if state else "OUT (cash)",
            "last_month_end_check": dates[last_check] if last_check is not None else None}
