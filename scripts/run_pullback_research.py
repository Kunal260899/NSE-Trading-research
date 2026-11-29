"""Pullback entry/exit/ranking research + walk-forward validation on downloaded history.

Examples
  python scripts/run_pullback_research.py baseline --from-date 2026-10-22 --to-date 2026-11-19
  python scripts/run_pullback_research.py sensitivity ...   # one-at-a-time parameter sensitivity
  python scripts/run_pullback_research.py exits ...         # exit comparison on fixed entries
  python scripts/run_pullback_research.py ranking ...       # why score != returns
  python scripts/run_pullback_research.py walk-forward --train-sessions 40 --test-sessions 10 ...
Outputs CSV/JSON under reports/research_<command>_<dates>/. Research only; nothing here trades.
"""
from __future__ import annotations

import argparse
import csv
import json
import sys
from dataclasses import asdict, replace
from datetime import date, time
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from trading_assistant.backtesting.health import evaluate_strategy_health  # noqa: E402
from trading_assistant.backtesting.stats import r_summary  # noqa: E402
from trading_assistant.market.timezones import format_ist  # noqa: E402
from trading_assistant.research.runner import (  # noqa: E402
    baseline_and_sensitivity, exit_and_ranking_reports, run_walk_forward, simulate_params,
)
from trading_assistant.storage.candle_csv import load_candle_directory  # noqa: E402
from trading_assistant.strategies.common import local_date  # noqa: E402
from trading_assistant.strategies.intraday_pullback import PullbackParams  # noqa: E402


def _json_default(value):
    if isinstance(value, (time, date)):
        return value.isoformat()
    if isinstance(value, float) and value in (float("inf"), float("-inf")):
        return str(value)
    return str(value)


def _write_csv(path: Path, rows: list[dict]) -> None:
    if not rows:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    names = list(dict.fromkeys(k for row in rows for k in row))
    with path.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=names)
        writer.writeheader()
        writer.writerows(rows)


def load_market(data_dir: Path, symbols: list[str] | None) -> dict:
    daily = load_candle_directory(data_dir / "daily")
    hourly = load_candle_directory(data_dir / "hourly_60m")
    five = load_candle_directory(data_dir / "intraday_5m")
    one = load_candle_directory(data_dir / "intraday_1m")
    for needed in ("NIFTY50", "NIFTY200"):
        if needed not in daily:
            raise SystemExit(f"Missing daily {needed}. Run download_research_data.py --timeframes daily")
    if "NIFTY200" not in five:
        raise SystemExit("Missing NIFTY200 5-minute benchmark (download intraday).")
    chosen = symbols or sorted(s for s in five if not s.startswith("NIFTY") and s in one)
    pick = lambda d: {s: d[s] for s in chosen if s in d}
    sessions = sorted({local_date(c.start_time) for s in chosen if s in five for c in five[s]})
    return {"daily": pick(daily), "hourly": pick(hourly), "five": pick(five), "one": pick(one),
            "nifty50": daily["NIFTY50"], "nifty200": daily["NIFTY200"], "nifty200_5m": five["NIFTY200"],
            "session_days": sessions}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("command", choices=("baseline", "sensitivity", "exits", "ranking", "walk-forward"))
    ap.add_argument("--data-dir", default="data/historical")
    ap.add_argument("--from-date"); ap.add_argument("--to-date")
    ap.add_argument("--symbols", help="comma list; default = every symbol with 1m+5m data")
    ap.add_argument("--output-dir", default="reports")
    ap.add_argument("--fee-bps-per-side", type=float, default=10.0)
    ap.add_argument("--slippage-bps-per-side", type=float, default=5.0)
    ap.add_argument("--train-sessions", type=int, default=40)
    ap.add_argument("--test-sessions", type=int, default=10)
    ap.add_argument("--min-train-trades", type=int, default=30)
    ap.add_argument("--capital-filter", type=float, help="only count signals affordable with this capital (Rs)")
    ap.add_argument("--risk-per-trade-pct", type=float, default=0.5)
    ap.add_argument("--rel-volume-min", type=float, default=2.0)
    ap.add_argument("--max-cost-r", type=float, default=None, help="skip signals whose round-trip cost exceeds this many R")
    ap.add_argument("--membership-csv", help="point-in-time index membership (symbol,from_date,to_date) to reduce survivorship bias")
    args = ap.parse_args()

    symbols = [s.strip().upper() for s in args.symbols.split(",")] if args.symbols else None
    market = load_market((PROJECT_ROOT / args.data_dir).resolve(), symbols)
    start = date.fromisoformat(args.from_date) if args.from_date else market["session_days"][0]
    end = date.fromisoformat(args.to_date) if args.to_date else market["session_days"][-1]
    base = PullbackParams(rel_volume_min=args.rel_volume_min, max_cost_r=args.max_cost_r)
    opts = dict(fee_bps=args.fee_bps_per_side, slippage_bps=args.slippage_bps_per_side, start=start, end=end)
    if args.membership_csv:
        from trading_assistant.research.membership import PointInTimeUniverse
        opts['candidate_filter'] = PointInTimeUniverse.from_csv(args.membership_csv).candidate_filter()
    else:
        print('WARNING: no --membership-csv; today\'s Nifty 200 list is used for all dates (survivorship bias).')
    out = PROJECT_ROOT / args.output_dir / f"research_{args.command}_{start}_{end}"
    n_sessions = len([d for d in market["session_days"] if start <= d <= end])
    print(f"{len(market['five'])} symbols, {n_sessions} sessions in window {start}..{end}")
    if n_sessions < 40:
        print("WARNING: <40 sessions. Treat every number below as exploratory noise, not evidence.")

    if args.command == "baseline":
        report = simulate_params(market, base, {}, **opts)
        sel, pool = report["trades"]["intraday"], report["qualified_trades"]["intraday"]
        summary = {"selected": r_summary(sel), "pool": r_summary(pool),
                   "legacy_metrics": report["metrics"]["intraday"],
                   "health_gate": evaluate_strategy_health(
                       report["metrics"]["intraday"], report["selection_comparison"]["intraday"])}
        (out).mkdir(parents=True, exist_ok=True)
        (out / "summary.json").write_text(json.dumps(summary, indent=2, default=_json_default))
        print(json.dumps(summary["selected"], indent=2, default=_json_default))
        print("Health gate:", summary["health_gate"]["status"], summary["health_gate"]["failures"])
    elif command_is(args, "sensitivity"):
        rows = baseline_and_sensitivity(market, base, **opts)
        _write_csv(out / "sensitivity.csv", rows)
        for r in rows:
            m = r["mean_r"]
            print(f"{r['variant']:<48} n={r['selected_trades']:>4} meanR={'n/a' if m is None else f'{m:+.3f}'}"
                  f" PF={r['profit_factor_r'] if r['profit_factor_r'] is None else round(r['profit_factor_r'], 2)}")
        print("\nExploratory only: choose NOTHING from this table without walk-forward confirmation.")
    elif args.command in ("exits", "ranking"):
        rep = exit_and_ranking_reports(market, base, **opts)
        if args.command == "exits":
            _write_csv(out / "exit_variants.csv", rep["exit_variants"])
            for r in rep["exit_variants"]:
                print(f"{r['variant']:<36} n={r['selected_trades']:>4} meanR={r['mean_r']} "
                      f"CI90=({r['mean_r_ci90_low']}, {r['mean_r_ci90_high']})")
        else:
            _write_csv(out / "feature_vs_r.csv", rep["feature_vs_r"])
            (out).mkdir(parents=True, exist_ok=True)
            (out / "ranking.json").write_text(json.dumps(
                {k: rep[k] for k in ("score_resolution", "policy_comparison", "lift_decomposition")},
                indent=2, default=_json_default))
            print(json.dumps(rep["score_resolution"], indent=2, default=_json_default))
            print(json.dumps(rep["lift_decomposition"], indent=2, default=_json_default))
            print("Policy comparison (mean R, sequential selection):")
            for k, v in rep["policy_comparison"].items():
                if k.endswith(("_desc", "_asc")) and k.split("_")[0] not in ("score",):
                    continue
                print(f"  {k:<28} {v}")
    else:
        wf = run_walk_forward(market, base, train_sessions=args.train_sessions, test_sessions=args.test_sessions,
                              min_train_trades=args.min_train_trades, capital_filter=args.capital_filter,
                              risk_pct=args.risk_per_trade_pct, **opts)
        rows = [{"train": f"{f.fold.train[0]}..{f.fold.train[1]}", "test": f"{f.fold.test[0]}..{f.fold.test[1]}",
                 "chosen": json.dumps(asdict(f.chosen_params), default=_json_default) if f.chosen_params else "NO_TRADE",
                 "train_mean_r": f.train_mean_r, "test_trades": f.test_trades, "test_mean_r": f.test_mean_r,
                 "chosen_test_rank_pct": f.chosen_test_rank_pct} for f in wf["folds"]]
        _write_csv(out / "walk_forward_folds.csv", rows)
        (out).mkdir(parents=True, exist_ok=True)
        (out / "walk_forward_summary.json").write_text(json.dumps(
            {"grid_size": wf["grid_size"], "oos_summary": wf["oos_summary"]}, indent=2, default=_json_default))
        print(json.dumps(wf["oos_summary"], indent=2, default=_json_default))
        print(f"{len(wf['folds'])} folds, grid={wf['grid_size']}. A mean OOS R that is not clearly > 0 "
              "(see CI via bootstrap) means: no validated edge.")
    print(f"\nReports: {out}")
    return 0


def command_is(args, name):
    return args.command == name


if __name__ == "__main__":
    raise SystemExit(main())
