"""Write a synthetic (edge-free) dataset in the real on-disk layout for offline dry runs."""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from trading_assistant.research.synthetic import make_market  # noqa: E402
from trading_assistant.storage.candle_csv import save_candles_csv  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--out", default="data/synthetic")
    ap.add_argument("--symbols", type=int, default=20)
    ap.add_argument("--sessions", type=int, default=30)
    ap.add_argument("--seed", type=int, default=1)
    args = ap.parse_args()
    market = make_market([f"SYN{i:03d}" for i in range(args.symbols)], sessions=args.sessions, seed=args.seed)
    root = Path(args.out)
    for symbol, candles in market["daily"].items():
        save_candles_csv(root / "daily" / f"{symbol}.csv", candles)
    for symbol, candles in market["hourly"].items():
        save_candles_csv(root / "hourly_60m" / f"{symbol}.csv", candles)
    for symbol, candles in market["five"].items():
        save_candles_csv(root / "intraday_5m" / f"{symbol}.csv", candles)
    for symbol, candles in market["one"].items():
        save_candles_csv(root / "intraday_1m" / f"{symbol}.csv", candles)
    save_candles_csv(root / "daily" / "NIFTY50.csv", market["nifty50"])
    save_candles_csv(root / "daily" / "NIFTY200.csv", market["nifty200"])
    save_candles_csv(root / "intraday_5m" / "NIFTY200.csv", market["nifty200_5m"])
    print(f"Wrote synthetic data to {root}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
