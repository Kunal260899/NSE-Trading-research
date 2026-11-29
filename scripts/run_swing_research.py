"""Swing research: breakdowns by year/regime, one-at-a-time sensitivity, and calendar walk-forward.

  python scripts/run_swing_research.py baseline     --from-date 2022-02-01 --to-date 2026-11-23 --capital-filter 100000
  python scripts/run_swing_research.py sensitivity  --from-date 2022-02-01 --to-date 2026-11-23
  python scripts/run_swing_research.py walk-forward --from-date 2022-02-01 --to-date 2026-11-23 --train-months 24 --test-months 6
Results go to reports/swing_<command>_<dates>/. Research only; nothing here trades.
"""
from __future__ import annotations

import argparse
import csv
import json
import sys
from dataclasses import asdict
from datetime import date
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from trading_assistant.backtesting.health import evaluate_strategy_health  # noqa: E402
from trading_assistant.backtesting.stats import r_summary  # noqa: E402
from trading_assistant.research.swing_runner import (  # noqa: E402
    baseline_and_sensitivity, period_reports, run_swing_walk_forward, simulate_swing,
)
from trading_assistant.storage.candle_csv import load_candle_directory  # noqa: E402
from trading_assistant.strategies.swing import SwingParams  # noqa: E402


def _default(v):
    return v.isoformat() if hasattr(v, "isoformat") else str(v)


def _write_csv(path: Path, rows: list[dict]) -> None:
    if not rows:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    names = list(dict.fromkeys(k for r in rows for k in r))
    with path.open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=names)
        w.writeheader()
        w.writerows(rows)


def _fmt(v, spec="+.3f"):
    return "n/a" if v is None else format(v, spec)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("command", choices=("baseline", "sensitivity", "walk-forward"))
    ap.add_argument("--data-dir", default="data/historical")
    ap.add_argument("--from-date", required=True); ap.add_argument("--to-date", required=True)
    ap.add_argument("--output-dir", default="reports")
    ap.add_argument("--max-open-positions", type=int, default=5)
    ap.add_argument("--fee-bps-per-side", type=float, default=10.0)
    ap.add_argument("--slippage-bps-per-side", type=float, default=5.0)
    ap.add_argument("--train-months", type=int, default=24)
    ap.add_argument("--test-months", type=int, default=6)
    ap.add_argument("--min-train-trades", type=int, default=30)
    ap.add_argument("--membership-csv", help="point-in-time membership (symbol,from_date,to_date)")
    args = ap.parse_args()

    root = (PROJECT_ROOT / args.data_dir).resolve()
    daily, hourly = load_candle_directory(root / "daily"), load_candle_directory(root / "hourly_60m")
    stocks = {s: c for s, c in daily.items() if not s.startswith("NIFTY")}
    market = {"daily": stocks, "hourly": hourly, "nifty50": daily["NIFTY50"], "nifty200": daily["NIFTY200"]}
    start, end = date.fromisoformat(args.from_date), date.fromisoformat(args.to_date)
    opts = dict(fee_bps=args.fee_bps_per_side, slippage_bps=args.slippage_bps_per_side,
                max_open_positions=args.max_open_positions, start=start, end=end)
    if args.membership_csv:
        from trading_assistant.research.membership import PointInTimeUniverse
        opts["candidate_filter"] = PointInTimeUniverse.from_csv(args.membership_csv).candidate_filter()
    else:
        print("WARNING: no --membership-csv; today's Nifty 200 list used for all dates (survivorship bias).")
    base = SwingParams()
    out = PROJECT_ROOT / args.output_dir / f"swing_{args.command}_{start}_{end}"
    out.mkdir(parents=True, exist_ok=True)

    if args.command == "baseline":
        rep = simulate_swing(market, base, {}, **{k: v for k, v in opts.items() if k not in ("start", "end")},
                             start=start, end=end)
        sel, pool = rep["trades"]["swing"], rep["qualified_trades"]["swing"]
        print("Selected:", json.dumps(r_summary(sel), default=_default, indent=1))
        print("Pool    :", json.dumps(r_summary(pool), default=_default))
        gate = evaluate_strategy_health(rep["metrics"]["swing"], rep["selection_comparison"]["swing"])
        print("Health gate:", gate["status"], gate["failures"])
        for name, rows in period_reports(sel).items():
            _write_csv(out / f"{name}.csv", rows)
            print(f"\n{name}:")
            for r in rows:
                pf = r["profit_factor_pct"]
                print(f"  {str(r['group']):<26} n={r['trades']:>4}  win {r['win_rate']:.0%}  mean {r['mean_return_pct']:+6.2f}%  "
                      f"R {r['mean_r']:+.2f}  PF {('n/a' if pf is None else format(pf, '.2f'))}")
    elif args.command == "sensitivity":
        rows = baseline_and_sensitivity(market, base, **opts)
        _write_csv(out / "sensitivity.csv", rows)
        for r in rows:
            print(f"{r['variant']:<42} n={r['selected_trades']:>4} meanR={_fmt(r['mean_r'])} "
                  f"CI90=({_fmt(r['mean_r_ci90_low'], '+.2f')},{_fmt(r['mean_r_ci90_high'], '+.2f')}) "
                  f"PF={_fmt(r['profit_factor_r'], '.2f')}")
        print("\nExploratory only. Adopt NOTHING from this table without walk-forward confirmation.")
    else:
        wf = run_swing_walk_forward(market, base, first=start, last=end, train_months=args.train_months,
                                    test_months=args.test_months, min_train_trades=args.min_train_trades, **opts)
        rows = [{"train": f"{f.fold.train[0]}..{f.fold.train[1]}", "test": f"{f.fold.test[0]}..{f.fold.test[1]}",
                 "chosen": json.dumps(asdict(f.chosen_params), default=_default) if f.chosen_params else "NO_TRADE",
                 "train_mean_r": f.train_mean_r, "test_trades": f.test_trades, "test_mean_r": f.test_mean_r}
                for f in wf["folds"]]
        _write_csv(out / "walk_forward_folds.csv", rows)
        _write_csv(out / "oos_by_year.csv", wf["oos_by_year"])
        _write_csv(out / "oos_by_regime.csv", wf["oos_by_regime"])
        (out / "walk_forward_summary.json").write_text(json.dumps(
            {"grid_size": wf["grid_size"], "oos_summary": wf["oos_summary"]}, indent=2, default=_default))
        print(json.dumps(wf["oos_summary"], indent=2, default=_default))
        for r in rows:
            print(r["test"], "| test n", r["test_trades"], "| test mean R", _fmt(r["test_mean_r"]), "|", r["chosen"][:110])
        print("\nOut-of-sample by year:")
        for r in wf["oos_by_year"]:
            print(f"  {r['group']}: n={r['trades']} mean {r['mean_return_pct']:+.2f}% R {r['mean_r']:+.2f}")
        print("\nA positive OOS mean R across most folds AND years is required; one good fold is not evidence.")
    print(f"\nReports: {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
