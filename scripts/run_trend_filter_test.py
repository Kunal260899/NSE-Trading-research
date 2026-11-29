"""Test trend / volatility filters with a cash fallback on the Nifty 200 (or any downloaded index).

  python scripts/run_trend_filter_test.py --cash-rate 0.06 --switch-cost-bps 10
Fixed textbook parameters, no optimisation. Prints CAGR, max drawdown, Sharpe, time out of the market
and switch counts against buy-and-hold, plus year-by-year returns and an SMA-length robustness check.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path
from zoneinfo import ZoneInfo

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from trading_assistant.research.trend_filter import compare, monthly_robustness, signal_now, sma_length_sweep  # noqa: E402
from trading_assistant.storage.candle_csv import load_candle_directory  # noqa: E402

IST = ZoneInfo("Asia/Kolkata")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--data-dir", default="data/historical")
    ap.add_argument("--index", default="NIFTY200")
    ap.add_argument("--cash-rate", type=float, default=0.06, help="annual return while in cash (liquid-fund proxy)")
    ap.add_argument("--switch-cost-bps", type=float, default=10.0)
    ap.add_argument("--robustness", action="store_true", help="month-end SMA: length/band sweep, check-day sweep, early vs late era")
    ap.add_argument("--signal-now", action="store_true", help="print the current month-end SMA200 position")
    args = ap.parse_args()
    raw = sorted(load_candle_directory((PROJECT_ROOT / args.data_dir / "daily").resolve())[args.index],
                 key=lambda c: c.start_time)
    # One bar per IST calendar day. Overlapping download chunks can leave the same day twice under
    # different timestamps, which silently shortens every moving average and distorts the results.
    by_day = {}
    for c in raw:
        by_day[c.start_time.astimezone(IST).date()] = c      # later file wins
    candles = [by_day[d] for d in sorted(by_day)]
    if len(candles) != len(raw):
        print(f"NOTE: removed {len(raw) - len(candles)} duplicate-day bars from {args.index} "
              f"({len(raw)} -> {len(candles)}).")
    dates = [c.start_time.astimezone(IST).date() for c in candles]
    closes = [c.close for c in candles]
    first_gap = max(((b - a).days, a) for a, b in zip(dates, dates[1:]))
    print(f"Largest gap between bars: {first_gap[0]} days after {first_gap[1]}")
    print(f"{args.index}: {len(closes)} daily bars, {dates[0]} to {dates[-1]} (price index, no dividends; no taxes)")
    if args.signal_now:
        s = signal_now(closes, dates)
        print(f"\nSignal as of {s['as_of']}: {args.index} close {s['close']:.2f}, SMA200 {s['sma']:.2f} ({s['pct_vs_sma']:+.1f}% vs SMA). "
              f"Month-end rule position: {s['position_now']} (last month-end check {s['last_month_end_check']}).")
        print("Informational only: this is a research rule, not advice.")
        return 0
    if args.robustness:
        rb = monthly_robustness(closes, dates, cash_rate=args.cash_rate, switch_cost_bps=args.switch_cost_bps)
        print(f"\nMONTH-END SMA ROBUSTNESS at {args.switch_cost_bps:.0f} bps per switch")
        print("\nSMA length x band (CAGR% / maxDD% / switches):")
        for r in rb["sweep"]:
            print(f"  SMA{r['length']:<4} band {r['band']*100:>3.0f}%   {r['cagr_pct']:>5.1f} / {r['max_drawdown_pct']:>6.1f} / {r['switches']:>3}")
        print("\nDoes the check day matter? (SMA200, no band; days before month end -> CAGR% / maxDD%)")
        days = rb["by_check_day"]
        for r in days:
            print(f"  {r['days_before_month_end']:>2} days before month end   {r['cagr_pct']:>5.1f} / {r['max_drawdown_pct']:>6.1f}")
        cg, dd = [r["cagr_pct"] for r in days], [r["max_drawdown_pct"] for r in days]
        print(f"  ALL {len(days)} check days: CAGR mean {sum(cg)/len(cg):.1f}% (min {min(cg):.1f}, max {max(cg):.1f}); "
              f"maxDD mean {sum(dd)/len(dd):.1f}% (worst {min(dd):.1f}, best {max(dd):.1f})")
        print("  -> judge the rule by the MEAN across check days, not by the best day.")
        print("\nEarly vs late era (buy-and-hold vs monthly SMA200):")
        for h in rb["halves"]:
            b, m = h["buy_hold"], h["monthly_sma200"]
            print(f"  {h['period']:<6} ({h['years']:.1f}y)  hold {b['cagr_pct']:>5.1f}% / {b['max_drawdown_pct']:>6.1f}%    "
                  f"monthly {m['cagr_pct']:>5.1f}% / {m['max_drawdown_pct']:>6.1f}%  switches {m['switches']}")
        return 0
    results = compare(closes, dates, cash_rate=args.cash_rate, switch_cost_bps=args.switch_cost_bps)
    print(f"\nEvaluated over {results[0]['years']:.1f} years (first 273 bars are warm-up for every variant)\n")
    print(f"{'variant':<20}{'CAGR%':>8}{'maxDD%':>9}{'Sharpe':>8}{'Calmar':>8}{'vol%':>7}{'switches':>9}{'<20d stints':>12}")
    for r in results:
        print(f"{r['variant']:<20}{r['cagr_pct']:>8.1f}{r['max_drawdown_pct']:>9.1f}{(r['sharpe'] or 0):>8.2f}"
              f"{(r['calmar'] or 0):>8.2f}{(r['ann_vol_pct'] or 0):>7.1f}{r['switches']:>9}{r['short_stints_under_20d']:>12}")
    years = sorted({y for r in results for y in r["yearly_pct"]})
    print("\nYear-by-year return %")
    print(f"{'year':<6}" + "".join(f"{r['variant'][:14]:>16}" for r in results))
    for y in years:
        print(f"{y:<6}" + "".join(f"{r['yearly_pct'].get(y, float('nan')):>16.1f}" for r in results))
    print("\nSMA length robustness (should be a plateau, not a spike):")
    for row in sma_length_sweep(closes, dates, cash_rate=args.cash_rate, switch_cost_bps=args.switch_cost_bps):
        print(f"  {row['variant']:<8} CAGR {row['cagr_pct']:>5.1f}%  maxDD {row['max_drawdown_pct']:>6.1f}%  switches {row['switches']}")
    print("\nA filter earns its place only if it cuts drawdown a lot while giving up little CAGR, consistently across SMA lengths.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
