"""Run after the market closes (about 16:00 IST) to refresh data and track swing paper trades.

  python scripts/swing_forward_tracker.py --start-date 2026-11-27 --capital 100000
The start date and strategy parameters are frozen in the state database on first run so results cannot be
quietly re-tuned. Prints tomorrow's watchlist, open positions, closed trades and a live-vs-backtest check.
Paper only: no orders are placed.
"""
from __future__ import annotations

import argparse
import csv
import os
import sys
from datetime import date
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from trading_assistant.live.notifier import ConsoleNotifier, TelegramNotifier  # noqa: E402
from trading_assistant.live.swing_tracker import run_tracker  # noqa: E402
from trading_assistant.providers.upstox.auth import load_env_file  # noqa: E402
from trading_assistant.storage.candle_csv import load_candle_directory  # noqa: E402


def _write(path: Path, rows: list[dict]) -> None:
    if not rows:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=list(dict.fromkeys(k for r in rows for k in r)))
        w.writeheader()
        w.writerows(rows)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--start-date", required=True, help="first signal date to count (frozen on first run)")
    ap.add_argument("--capital", type=float, default=100000.0)
    ap.add_argument("--risk-per-trade-pct", type=float, default=0.5)
    ap.add_argument("--max-positions", type=int, default=5)
    ap.add_argument("--data-dir", default="data/historical")
    ap.add_argument("--state-db", default="data/swing_forward.sqlite")
    ap.add_argument("--output-dir", default="reports/swing_forward")
    ap.add_argument("--expected-mean-r", type=float, help="backtest mean R to compare forward results against")
    ap.add_argument("--expected-sd-r", type=float)
    args = ap.parse_args()

    load_env_file(PROJECT_ROOT / ".env")
    root = (PROJECT_ROOT / args.data_dir).resolve()
    daily, hourly = load_candle_directory(root / "daily"), load_candle_directory(root / "hourly_60m")
    market = {"daily": {s: c for s, c in daily.items() if not s.startswith("NIFTY")}, "hourly": hourly,
              "nifty50": daily["NIFTY50"], "nifty200": daily["NIFTY200"]}
    result = run_tracker(market, db_path=PROJECT_ROOT / args.state_db, start_date=date.fromisoformat(args.start_date),
                         capital=args.capital, risk_pct=args.risk_per_trade_pct, max_positions=args.max_positions,
                         expected_mean_r=args.expected_mean_r, expected_sd_r=args.expected_sd_r)
    out = PROJECT_ROOT / args.output_dir
    _write(out / "watchlist.csv", result.watchlist)
    _write(out / "open_positions.csv", result.open_positions)
    _write(out / "closed_trades.csv", result.closed_trades)

    print(f"Data as of {result.as_of}. PAPER TRACKING ONLY, not advice.\n")
    print("TOMORROW'S WATCHLIST (passed daily rules; needs a bullish first hourly candle closing above today's close):")
    for r in result.watchlist or [{"symbol": "(none)", "score": "-", "close": "-", "rsi14": "-", "rel_volume": "-"}]:
        print(f"  {r['symbol']:<14} score {r.get('score', '-'):>5} close {r['close']:>9} rsi {r['rsi14']:>5} relvol {r['rel_volume']:>5}")
    print("\nOPEN PAPER POSITIONS:")
    for o in result.open_positions or []:
        print(f"  {o['symbol']:<14} x{o['qty']} entry {o['entry_price']} stop {o['stop']} target {o['target']} "
              f"last {o['last_mark']} unrealised Rs {o['unrealized']:+.2f}")
    if not result.open_positions:
        print("  (none)")
    s = result.summary
    print(f"\nSince {s['start_date']}: closed {s['closed_trades']}, realised Rs {s['realised_pnl']:+.2f}, "
          f"unrealised Rs {s['unrealised_pnl']:+.2f}, equity Rs {s['equity_incl_unrealised']:,.2f}")
    if "vs_backtest" in s:
        print("Forward vs backtest:", s["vs_backtest"])
    if result.new_signals:
        print("\nNEW SINCE LAST RUN:")
        for line in result.new_signals:
            print("  " + line)
        token, chat = os.getenv("TELEGRAM_BOT_TOKEN", ""), os.getenv("TELEGRAM_CHAT_ID", "")
        notifier = TelegramNotifier(token, chat) if token and chat else ConsoleNotifier()
        if token and chat:
            notifier.send("<b>Swing paper tracker</b>\n" + "\n".join(result.new_signals[:15]))
    print(f"\nCSV files in {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
