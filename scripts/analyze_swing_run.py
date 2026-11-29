"""Compare a swing backtest's paper portfolio with buy-and-hold Nifty 200 and test concentration.

  python scripts/analyze_swing_run.py --report-dir reports_swing_100k\\backtest_swing_2022-02-01_2026-11-23 --capital 100000
Writes swing_run_analysis.xlsx (summary, yearly vs index, concentration, equity-curve chart) into the report dir.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from trading_assistant.research.portfolio_analysis import analyze, read_csv, write_workbook  # noqa: E402
from trading_assistant.storage.candle_csv import load_candle_directory  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--report-dir", required=True)
    ap.add_argument("--capital", type=float, required=True, help="starting capital used in that backtest")
    ap.add_argument("--data-dir", default="data/historical")
    ap.add_argument("--index", default="NIFTY200")
    args = ap.parse_args()
    report = Path(args.report_dir)
    fills, trades = read_csv(report / "paper_portfolio_fills.csv"), read_csv(report / "simulated_trades.csv")
    index = load_candle_directory((PROJECT_ROOT / args.data_dir / "daily").resolve()).get(args.index, [])
    if not index:
        print(f"WARNING: no {args.index} daily candles found; index comparison skipped.")
    result = analyze(fills, trades, index, args.capital)
    s = result["strategy"]
    print(f"Period {result['start']} to {result['end']} ({result['years']:.1f} years), capital Rs {args.capital:,.0f}")
    print(f"Strategy : total {s['total_return_pct']:+.1f}%  CAGR {s['cagr_pct']:+.1f}%  realised max drawdown {s['max_drawdown_realised_pct']:.1f}%")
    if "index" in result:
        i = result["index"]
        print(f"Nifty 200: total {i['total_return_pct']:+.1f}%  CAGR {i['cagr_pct']:+.1f}%  max drawdown {i['max_drawdown_pct']:.1f}%")
        b = result["beta_alpha"]
        if b["beta"] is not None:
            print(f"Weekly beta {b['beta']:.2f}, correlation {b['correlation']:.2f}, alpha {b['alpha_pct_per_year']:+.1f}%/yr (noisy)")
    print("\nYear     strategy    index    excess")
    for r in result["yearly"]:
        print(f"{r['year']}   {r['strategy_return_pct']:+8.1f}% {r['index_return_pct']:+8.1f}% {r['excess_pct']:+8.1f}%")
    c = result["concentration"]
    print(f"\nTrades {c['trades']}: mean {c['mean_return_pct']:+.2f}%, PF {c['profit_factor']:.2f}; top-5 symbols = {c['top5_symbol_share_of_total_pct']:.0f}% of total profit")
    for r in c["leave_out_top_symbols"]:
        print(f"  without top {r['dropped']} symbols: mean {r['mean_return_pct']:+.2f}%  PF {r['profit_factor']:.2f}  ({', '.join(r['symbols'])})")
    out = write_workbook(report / "swing_run_analysis.xlsx", result)
    print(f"\nWorkbook with chart: {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
