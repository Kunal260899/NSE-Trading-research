"""Explain a zero-trade swing backtest: stage-by-stage funnel plus data-coverage problems."""
from __future__ import annotations

import argparse
import csv
import json
import sys
from datetime import date
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from trading_assistant.storage.candle_csv import load_candle_directory  # noqa: E402
from trading_assistant.strategies.swing_diagnostics import swing_funnel  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--data-dir", default="data/historical")
    ap.add_argument("--from-date"); ap.add_argument("--to-date")
    ap.add_argument("--minimum-score", type=float, default=70.0)
    ap.add_argument("--output-dir", default="reports")
    ap.add_argument("--watchlist", action="store_true",
                    help="also evaluate the newest daily bar: stocks to watch for confirmation next session")
    args = ap.parse_args()
    root = (PROJECT_ROOT / args.data_dir).resolve()
    daily, hourly = load_candle_directory(root / "daily"), load_candle_directory(root / "hourly_60m")
    stocks = {s: c for s, c in daily.items() if not s.startswith("NIFTY")}
    result = swing_funnel(
        stocks, hourly, daily["NIFTY50"], daily["NIFTY200"], minimum_score=args.minimum_score,
        start_date=date.fromisoformat(args.from_date) if args.from_date else None,
        end_date=date.fromisoformat(args.to_date) if args.to_date else None,
        include_latest=args.watchlist)
    for row in result["funnel"]:
        print(f"{row['stage']:<30}{row['survivors']:>8}")
    print("\nFirst stage with zero survivors:", result["first_stage_with_zero_survivors"])
    print("Data issues:", json.dumps(result["data_issues"]))
    print("Market regime on evaluated days:", json.dumps(result["regime_days_seen"]))
    rows = sorted(result["rows"], key=lambda r: (r["signal_date"], r["symbol"]))
    out = PROJECT_ROOT / args.output_dir / "swing_candidates.csv"
    out.parent.mkdir(parents=True, exist_ok=True)
    if rows:
        names = list(dict.fromkeys(k for r in rows for k in r))
        with out.open("w", newline="", encoding="utf-8") as fh:
            writer = csv.DictWriter(fh, fieldnames=names)
            writer.writeheader(); writer.writerows(rows)
    picks = [r for r in rows if r["stage_reached"].startswith("PICK")]
    print(f"\nWrote {len(rows)} candidate rows ({len(picks)} full picks) to {out}")
    latest = max((r["signal_date"] for r in rows), default=None)
    if latest:
        print(f"\nStocks that reached the daily-signal stage on the latest signal date {latest}:")
        for r in rows:
            if r["signal_date"] == latest:
                print(f"  {r['symbol']:<14} score {r.get('score','-'):>5}  close {r['close']:>9}  rsi {r['rsi14']:>5}  "
                      f"relvol {r['rel_volume']:>5}  -> {r['stage_reached']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
