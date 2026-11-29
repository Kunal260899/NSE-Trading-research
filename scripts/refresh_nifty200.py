from __future__ import annotations

import argparse
from pathlib import Path

from trading_assistant.market.universe import refresh_nifty200_csv


def main() -> None:
    project_root = Path(__file__).resolve().parents[1]
    default_path = project_root / "config" / "nifty200.csv"

    parser = argparse.ArgumentParser(
        description="Refresh config/nifty200.csv from the official NSE Indices list."
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=default_path,
        help=f"Destination CSV (default: {default_path})",
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=20.0,
        help="HTTP timeout in seconds (default: 20)",
    )
    args = parser.parse_args()

    constituents = refresh_nifty200_csv(
        args.output,
        timeout_seconds=args.timeout,
    )
    print(f"Updated {args.output} with {len(constituents)} Nifty 200 symbols.")


if __name__ == "__main__":
    main()
