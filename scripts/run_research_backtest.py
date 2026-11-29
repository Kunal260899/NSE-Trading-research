from __future__ import annotations

import argparse
import csv
import json
import sys
from dataclasses import asdict
from datetime import date, datetime, time
from math import isfinite
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from trading_assistant.backtesting.engine import run_strategy_backtests, simulate_paper_portfolio  # noqa: E402
from trading_assistant.backtesting.models import is_data_end_mark  # noqa: E402
from trading_assistant.backtesting.health import evaluate_strategy_health  # noqa: E402
from trading_assistant.backtesting.diagnostics import build_trade_diagnostics  # noqa: E402
from trading_assistant.market.universe import load_nifty200  # noqa: E402
from trading_assistant.market.timezones import format_ist  # noqa: E402
from trading_assistant.storage.candle_csv import load_candle_directory  # noqa: E402


def _json_safe(value):
    if isinstance(value, dict):
        return {key: _json_safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(item) for item in value]
    if isinstance(value, datetime):
        return format_ist(value)
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, float) and not isfinite(value):
        return "inf" if value > 0 else "-inf" if value < 0 else None
    return value


def _write_rows(path: Path, fieldnames: list[str], rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)


def _candidate_row(candidate, trade=None) -> dict:
    row = {
        "strategy": candidate.strategy,
        "setup_variant": candidate.setup_variant,
        "symbol": candidate.symbol,
        "signal_time": format_ist(candidate.signal_time),
        "confirmation_time": format_ist(candidate.confirmation_time),
        "entry_time": format_ist(candidate.entry_time),
        "reference_price": candidate.reference_price,
        "stop_price": candidate.stop_price,
        "target_price": candidate.target_price,
        "score": round(candidate.score, 2),
        "risk_reward": round(candidate.risk_reward, 2),
        "regime": candidate.regime,
        "risk_multiplier": candidate.risk_multiplier,
        "exit_policy": trade.exit_policy if trade is not None else "",
        "active_target_price": (
            round(trade.active_target_price, 4)
            if trade is not None and trade.active_target_price is not None else ""
        ),
        "first_scale_price": (
            round(trade.first_scale_price, 4)
            if trade is not None and trade.first_scale_price is not None else ""
        ),
        "first_scale_r": trade.first_scale_r if trade is not None and trade.first_scale_r is not None else "",
        "trailing_activation_r": trade.trailing_activation_r if trade is not None and trade.trailing_activation_r is not None else "",
        "trailing_atr_multiple": trade.trailing_atr_multiple if trade is not None and trade.trailing_atr_multiple is not None else "",
        "partial_exit_fraction": trade.partial_exit_fraction if trade is not None and trade.partial_exit_fraction is not None else "",
        "reasons": " | ".join(candidate.reasons),
    }
    if trade is not None:
        row.update({
            "expected_entry_fill": round(trade.entry_fill, 4),
            "planned_target_price": (
                round(trade.planned_target_price, 4)
                if trade.planned_target_price is not None else ""
            ),
            "expected_net_reward_risk": (
                round(trade.expected_net_reward_risk, 4)
                if trade.expected_net_reward_risk is not None else ""
            ),
            "execution_level_policy": trade.execution_level_policy,
        })
    return row


def _trade_row(trade) -> dict:
    candidate = trade.candidate
    return {
        "strategy": candidate.strategy,
        "setup_variant": candidate.setup_variant,
        "symbol": candidate.symbol,
        "signal_time": format_ist(candidate.signal_time),
        "confirmation_time": format_ist(candidate.confirmation_time),
        "entry_time": format_ist(candidate.entry_time),
        "exit_time": format_ist(trade.exit_time),
        "score": round(candidate.score, 2),
        "entry_fill": round(trade.entry_fill, 4),
        "exit_fill": round(trade.exit_fill, 4),
        "stop_price": round(candidate.stop_price, 4),
        "target_price": round(candidate.target_price, 4),
        "planned_target_price": (
            round(trade.planned_target_price, 4)
            if trade.planned_target_price is not None else ""
        ),
        "expected_net_reward_risk": (
            round(trade.expected_net_reward_risk, 4)
            if trade.expected_net_reward_risk is not None else ""
        ),
        "execution_level_policy": trade.execution_level_policy,
        "exit_policy": trade.exit_policy,
        "active_target_price": (
            round(trade.active_target_price, 4)
            if trade.active_target_price is not None else ""
        ),
        "first_scale_price": (
            round(trade.first_scale_price, 4)
            if trade.first_scale_price is not None else ""
        ),
        "first_scale_r": trade.first_scale_r if trade.first_scale_r is not None else "",
        "trailing_activation_r": trade.trailing_activation_r if trade.trailing_activation_r is not None else "",
        "trailing_atr_multiple": trade.trailing_atr_multiple if trade.trailing_atr_multiple is not None else "",
        "partial_exit_fraction": trade.partial_exit_fraction if trade.partial_exit_fraction is not None else "",
        "exit_legs_json": json.dumps([
            {
                "fraction": round(leg.fraction, 6),
                "exit_time_ist": format_ist(leg.exit_time),
                "raw_price": round(leg.raw_price, 4),
                "exit_fill": round(leg.exit_fill, 4),
                "reason": leg.reason,
            }
            for leg in trade.exit_legs
        ], ensure_ascii=False),
        "gross_pnl_per_share": round(trade.gross_pnl_per_share, 4),
        "net_pnl_per_share": round(trade.net_pnl_per_share, 4),
        "gross_return_pct": round(trade.gross_return_pct, 4),
        "net_return_pct": round(trade.net_return_pct, 4),
        "benchmark_return_pct": (
            round(trade.benchmark_return_pct, 4)
            if trade.benchmark_return_pct is not None else ""
        ),
        "exit_reason": trade.exit_reason,
    }


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Replay historical Nifty 200 signals and evaluate paper-trade results."
    )
    parser.add_argument("--mode", choices=("intraday", "swing", "both"), default="both")
    parser.add_argument("--from-date", required=True, help="First signal date YYYY-MM-DD")
    parser.add_argument("--to-date", required=True, help="Last signal date YYYY-MM-DD")
    parser.add_argument("--data-dir", default="data/historical")
    parser.add_argument("--symbols", help="Optional comma-separated symbols to restrict the replay")
    parser.add_argument(
        "--selection-mode", choices=("sequential", "top-n"), default="sequential",
        help="sequential holds one position until exit, then takes the next eligible signal; top-n is legacy comparison mode",
    )
    parser.add_argument("--top-n", type=int, default=5, help="Used only with --selection-mode top-n")
    parser.add_argument("--minimum-score", type=float, default=70.0)
    parser.add_argument(
        "--intraday-setup", choices=("breakout", "pullback"), default="breakout",
        help="Intraday setup to research: existing breakout momentum or new pullback-confirmed momentum",
    )
    parser.add_argument(
        "--execution-level-policy", choices=("cost-aware", "legacy"), default="cost-aware",
        help="cost-aware recalculates targets from the expected executable entry and all-in costs; legacy preserves original target levels",
    )
    parser.add_argument(
        "--exit-policy",
        choices=("fixed_1_5r", "partial_1r_atr_trail", "atr_trailing_1r"),
        default="fixed_1_5r",
        help="Exit model: fixed 1.5R baseline, 50%% scale-out at +1R then ATR trail, or full-position ATR trail after +1R",
    )
    parser.add_argument(
        "--partial-exit-fraction", type=float, default=0.5,
        help="Fraction closed at +1R for partial_1r_atr_trail (default 0.5)",
    )
    parser.add_argument(
        "--trailing-atr-multiple", type=float, default=2.0,
        help="Chandelier distance in entry-time ATR multiples (default 2.0)",
    )
    parser.add_argument(
        "--trailing-activation-r", type=float, default=1.0,
        help="Arm ATR trailing after price reaches this net R multiple (default 1.0)",
    )
    parser.add_argument(
        "--entry-cutoff-time", help="Optional latest intraday entry time in IST, HH:MM (for example 14:30)",
    )
    parser.add_argument(
        "--relative-volume-min", type=float, default=1.5,
        help="Minimum intraday relative-volume multiple (default 1.5)",
    )
    parser.add_argument("--fee-bps-per-side", type=float, default=10.0,
                        help="Estimated all-in charges in bps per side; tune to your actual plan")
    parser.add_argument("--slippage-bps-per-side", type=float, default=5.0)
    parser.add_argument("--capital", type=float, default=1000.0)
    parser.add_argument("--risk-per-trade-pct", type=float, default=0.5)
    parser.add_argument("--max-open-positions", type=int, default=1,
                        help="Portfolio slots; default 1 means hold one stock until its simulated exit")
    parser.add_argument("--output-dir", default="reports")
    args = parser.parse_args()

    try:
        start_date = date.fromisoformat(args.from_date)
        end_date = date.fromisoformat(args.to_date)
        if start_date > end_date:
            raise ValueError("from-date must be on or before to-date")
        if args.top_n < 1 or args.max_open_positions < 1 or not 0 <= args.minimum_score <= 100:
            raise ValueError("top-n must be positive and minimum-score must be 0..100")
        if args.fee_bps_per_side < 0 or args.slippage_bps_per_side < 0:
            raise ValueError("fee and slippage assumptions cannot be negative")
        if args.relative_volume_min <= 0:
            raise ValueError("relative-volume-min must be positive")
        if not 0 < args.partial_exit_fraction < 1:
            raise ValueError("partial-exit-fraction must be between 0 and 1")
        if args.trailing_atr_multiple <= 0 or args.trailing_activation_r <= 0:
            raise ValueError("trailing ATR multiple and activation R must be positive")
        entry_cutoff_time = time.fromisoformat(args.entry_cutoff_time) if args.entry_cutoff_time else None
        if entry_cutoff_time and entry_cutoff_time.tzinfo is not None:
            raise ValueError("entry-cutoff-time must be a local IST time without a timezone offset")
    except ValueError as exc:
        parser.error(str(exc))

    data_root = (PROJECT_ROOT / args.data_dir).resolve()
    daily_all = load_candle_directory(data_root / "daily")
    hourly_all = load_candle_directory(data_root / "hourly_60m")
    five_all = load_candle_directory(data_root / "intraday_5m")
    one_all = load_candle_directory(data_root / "intraday_1m")

    required_benchmarks = ("NIFTY50", "NIFTY200")
    missing_benchmarks = [name for name in required_benchmarks if name not in daily_all]
    if missing_benchmarks:
        print("Missing daily benchmark data: " + ", ".join(missing_benchmarks))
        print("Run: python scripts/download_research_data.py --timeframes daily")
        return 2

    universe = [item.symbol for item in load_nifty200(PROJECT_ROOT / "config" / "nifty200.csv")]
    if args.symbols:
        requested = [item.strip().upper() for item in args.symbols.split(",") if item.strip()]
        unknown = sorted(set(requested) - set(universe))
        if unknown:
            print("Symbols not in config/nifty200.csv: " + ", ".join(unknown))
            return 2
        universe = requested

    daily = {symbol: daily_all[symbol] for symbol in universe if symbol in daily_all}
    hourly = {symbol: hourly_all[symbol] for symbol in universe if symbol in hourly_all}
    five = {symbol: five_all[symbol] for symbol in universe if symbol in five_all}
    one = {symbol: one_all[symbol] for symbol in universe if symbol in one_all}
    nifty50 = daily_all["NIFTY50"]
    nifty200 = daily_all["NIFTY200"]
    nifty200_5m = five_all.get("NIFTY200", ())
    nifty200_hourly = hourly_all.get("NIFTY200", ())

    if args.mode in {"intraday", "both"} and (not five or not one or not nifty200_5m):
        print("Intraday replay needs intraday_5m, intraday_1m and NIFTY200 5-minute CSVs.")
        print("Run: python scripts/download_research_data.py --timeframes intraday")
        return 2
    if args.mode in {"swing", "both"} and (not daily or not hourly):
        print("Swing replay needs daily stock candles and hourly_60m stock candles.")
        print("Run: python scripts/download_research_data.py --timeframes daily,hourly")
        return 2

    print(f"Loaded data: daily={len(daily)} equities, hourly={len(hourly)}, 5m={len(five)}, 1m={len(one)}")
    if args.mode in {"swing", "both"} and len(daily) < len(universe):
        print(f"WARNING: daily history is missing for {len(universe) - len(daily)} requested symbols.")
    if args.mode in {"swing", "both"} and len(hourly) < len(universe):
        print(f"WARNING: hourly history is missing for {len(universe) - len(hourly)} requested symbols.")
    if args.mode in {"intraday", "both"} and (len(five) < len(universe) or len(one) < len(universe)):
        print("WARNING: intraday history is incomplete for part of the requested universe.")
    if args.mode in {"swing", "both"} and not nifty200_hourly:
        print("WARNING: NIFTY200 hourly benchmark data is missing; swing benchmark returns will use completed daily bars.")
    print(f"Replaying signal dates {start_date} through {end_date}, mode={args.mode}")
    report = run_strategy_backtests(
        mode=args.mode, daily_by_symbol=daily, hourly_by_symbol=hourly,
        five_minute_by_symbol=five, one_minute_by_symbol=one,
        nifty50_daily=nifty50, nifty200_daily=nifty200,
        nifty200_five_minute=nifty200_5m,
        nifty200_hourly=nifty200_hourly,
        start_date=start_date, end_date=end_date, top_n=args.top_n,
        minimum_score=args.minimum_score,
        fee_bps_per_side=args.fee_bps_per_side,
        slippage_bps_per_side=args.slippage_bps_per_side,
        selection_mode=args.selection_mode,
        max_open_positions=args.max_open_positions,
        execution_level_policy=args.execution_level_policy,
        intraday_entry_cutoff_time=entry_cutoff_time,
        intraday_relative_volume_min=args.relative_volume_min,
        intraday_setup=args.intraday_setup,
        exit_policy=args.exit_policy,
        partial_exit_fraction=args.partial_exit_fraction,
        trailing_atr_multiple=args.trailing_atr_multiple,
        trailing_activation_r=args.trailing_activation_r,
    )
    qualified_candidates = [
        candidate for qualified in report["qualified_candidates"].values()
        for candidate in qualified
    ]
    all_trades = [trade for trades in report["trades"].values() for trade in trades]
    open_marks = [trade for trade in all_trades if is_data_end_mark(trade.exit_reason)]
    completed_selected_trades = [trade for trade in all_trades if not is_data_end_mark(trade.exit_reason)]
    qualified_trades = [
        trade for trades in report["qualified_trades"].values() for trade in trades
    ]
    # Do not liquidate positions merely because the downloaded dataset ended.
    # Incomplete trades are reported separately in open_marks.csv.
    portfolio = simulate_paper_portfolio(
        completed_selected_trades, starting_capital=args.capital,
        risk_per_trade_pct=args.risk_per_trade_pct,
        max_open_positions=args.max_open_positions,
        fee_bps_per_side=args.fee_bps_per_side,
        slippage_bps_per_side=args.slippage_bps_per_side,
    )

    report_dir = (PROJECT_ROOT / args.output_dir / f"backtest_{args.mode}_{start_date}_{end_date}").resolve()
    report_dir.mkdir(parents=True, exist_ok=True)
    signal_rows = [
        _candidate_row(trade.candidate, trade=trade) for trade in all_trades
    ]
    qualified_signal_rows = [_candidate_row(candidate) for candidate in qualified_candidates]
    trade_rows = [_trade_row(trade) for trade in all_trades]
    qualified_trade_rows = [_trade_row(trade) for trade in qualified_trades]
    open_mark_rows = [_trade_row(trade) for trade in open_marks]
    _write_rows(
        report_dir / "selected_signals.csv",
        list(signal_rows[0]) if signal_rows else ["strategy", "symbol"], signal_rows,
    )
    _write_rows(
        report_dir / "all_qualified_signals.csv",
        list(qualified_signal_rows[0]) if qualified_signal_rows else ["strategy", "symbol"],
        qualified_signal_rows,
    )
    _write_rows(
        report_dir / "simulated_trades.csv",
        list(trade_rows[0]) if trade_rows else ["strategy", "symbol"], trade_rows,
    )
    _write_rows(
        report_dir / "qualified_candidate_trades.csv",
        list(qualified_trade_rows[0]) if qualified_trade_rows else ["strategy", "symbol"],
        qualified_trade_rows,
    )
    _write_rows(
        report_dir / "open_marks.csv",
        list(open_mark_rows[0]) if open_mark_rows else ["strategy", "symbol", "exit_reason"],
        open_mark_rows,
    )
    diagnostic_rows = build_trade_diagnostics(qualified_trades)
    _write_rows(
        report_dir / "diagnostic_breakdowns.csv",
        list(diagnostic_rows[0]) if diagnostic_rows else [
            "dimension", "bucket", "trades", "wins", "losses", "win_rate_pct",
            "average_net_return_pct", "median_net_return_pct", "profit_factor",
            "average_score", "average_expected_net_reward_risk", "average_benchmark_return_pct",
        ],
        diagnostic_rows,
    )

    portfolio_rows = [asdict(fill) for fill in portfolio["fills"]]
    for row in portfolio_rows:
        for key, value in tuple(row.items()):
            if isinstance(value, datetime):
                row[key] = format_ist(value)
    _write_rows(
        report_dir / "paper_portfolio_fills.csv",
        list(portfolio_rows[0]) if portfolio_rows else ["symbol", "strategy", "status"],
        portfolio_rows,
    )
    strategy_health = {
        strategy: evaluate_strategy_health(
            report["metrics"].get(strategy, {}),
            report["selection_comparison"].get(strategy, {}),
        )
        for strategy in report["metrics"] if strategy != "combined"
    }
    with (report_dir / "strategy_health.json").open("w", encoding="utf-8") as stream:
        json.dump(_json_safe(strategy_health), stream, indent=2, allow_nan=False)

    summary = {
        "period": {"from": start_date.isoformat(), "to": end_date.isoformat()},
        "mode": args.mode,
        "universe_requested": len(universe),
        "universe_with_daily_data": len(daily),
        "candidates_selected": {key: len(value) for key, value in report["selected_candidates"].items()},
        "candidates_qualified": {key: len(value) for key, value in report["qualified_candidates"].items()},
        "trades_simulated": {key: len(value) for key, value in report["trades"].items()},
        "selected_open_at_data_end": {
            strategy: sum(1 for trade in trades if is_data_end_mark(trade.exit_reason))
            for strategy, trades in report["trades"].items()
        },
        "selected_completed_trades": {
            strategy: sum(1 for trade in trades if not is_data_end_mark(trade.exit_reason))
            for strategy, trades in report["trades"].items()
        },
        "qualified_trades_simulated_independently": {
            key: len(value) for key, value in report["qualified_trades"].items()
        },
        "metrics": report["metrics"],
        "qualified_pool_metrics": report["qualified_metrics"],
        "selection_policy": report["selection_policy"],
        "selection_comparison": report["selection_comparison"],
        "exit_policy": report["exit_policy"],
        "strategy_health": strategy_health,
        "data_coverage": {
            "requested_symbols": len(universe),
            "daily_equities": len(daily),
            "hourly_equities": len(hourly),
            "intraday_5m_equities": len(five),
            "intraday_1m_equities": len(one),
            "missing_daily_symbols": sorted(set(universe) - set(daily)),
            "missing_hourly_symbols": sorted(set(universe) - set(hourly)),
            "missing_intraday_5m_symbols": sorted(set(universe) - set(five)),
            "missing_intraday_1m_symbols": sorted(set(universe) - set(one)),
            "nifty50_daily_candles": len(nifty50),
            "nifty200_daily_candles": len(nifty200),
            "nifty200_5m_candles": len(nifty200_5m),
            "nifty200_hourly_candles": len(nifty200_hourly),
        },
        "paper_portfolio": {
            key: value for key, value in portfolio.items() if key not in {"fills"}
        },
        "assumptions": {
            "fee_bps_per_side": args.fee_bps_per_side,
            "slippage_bps_per_side": args.slippage_bps_per_side,
            "starting_capital_inr": args.capital,
            "risk_per_trade_pct": args.risk_per_trade_pct,
            "selection_mode": args.selection_mode,
            "max_open_positions": args.max_open_positions,
            "execution_level_policy": args.execution_level_policy,
            "intraday_entry_cutoff_time_ist": (
                entry_cutoff_time.isoformat() if entry_cutoff_time else None
            ),
            "intraday_relative_volume_min": args.relative_volume_min,
            "intraday_setup": args.intraday_setup,
            "exit_policy": args.exit_policy,
            "partial_exit_fraction": args.partial_exit_fraction,
            "trailing_atr_multiple": args.trailing_atr_multiple,
            "trailing_activation_r": args.trailing_activation_r,
            "legacy_top_n": args.top_n if args.selection_mode == "top-n" else None,
            "timestamp_display_timezone": "Asia/Kolkata",
            "timestamp_storage_timezone": "UTC",
            "minimum_score": args.minimum_score,
            "ambiguous_ohlc_stop_and_target_same_bar": "stop first",
            "order_execution": "disabled; simulated only",
            "unfinished_trades": "listed in open_marks.csv and excluded from completed-trade metrics and realized-cash portfolio simulation",
        },
        "limitations": [
            "Current Nifty 200 membership applied to historical dates; survivorship bias remains.",
            "Backtest results are only as complete as the downloaded candle files.",
            "Fees and slippage are editable estimates, not a broker charge calculation.",
            "The score and thresholds are research hypotheses, not validated predictions.",
            "Trades still open at the end of downloaded data are marked in open_marks.csv and excluded from completed-trade metrics.",
            "Sequential selection is an event-driven historical replay: candidates arriving while configured portfolio slots are occupied are skipped, not queued.",
            "Strategy health status is a research gate only; it does not enable live order execution or certify future profitability.",
            "Daily Nifty 50/Nifty 200 market regime uses only completed daily bars as of each signal.",
            "Cost-aware execution levels preserve the requested net reward/risk after estimated entry/exit slippage and fees; adjusted targets may be farther away than the original technical target.",
            "Diagnostic breakdowns use independently simulated qualified candidates, which overlap in time and are exploratory rather than portfolio results.",
        ],
    }
    with (report_dir / "summary.json").open("w", encoding="utf-8") as stream:
        json.dump(_json_safe(summary), stream, indent=2, allow_nan=False)

    print("\nBacktest summary")
    for strategy, metrics in report["metrics"].items():
        if strategy == "combined":
            continue
        print(f"\n{strategy.upper()}")
        for key in ("trades", "win_rate_pct", "profit_factor", "expectancy_per_trade_pct",
                    "average_net_return_pct", "max_drawdown_pct",
                    "average_excess_return_pct", "rank_score_return_spearman"):
            print(f"  {key}: {metrics.get(key)}")
        comparison = report["selection_comparison"].get(strategy, {})
        print("  Sequential selection comparison:" if args.selection_mode == "sequential" else "  Top-N selection comparison:")
        comparison_keys = (
            ("selected_trades", "qualified_trades", "selected_average_net_return_pct",
             "qualified_pool_average_net_return_pct", "selection_lift_vs_qualified_pool_pct_points",
             "selected_win_rate_pct")
            if args.selection_mode == "sequential" else
            ("selected_trades", "qualified_trades", "top_n_average_net_return_pct",
             "qualified_pool_average_net_return_pct", "top_n_lift_vs_qualified_pool_pct_points",
             "average_hindsight_best_qualified_return_pct")
        )
        for key in comparison_keys:
            print(f"    {key}: {comparison.get(key)}")
        health = evaluate_strategy_health(metrics, comparison)
        print(f"  Strategy health gate: {health['status']}")
        for reason in health["failures"]:
            print(f"    BLOCK: {reason}")
    print(f"\nOpen marks at end of downloaded data: {len(open_marks)} (excluded from realized portfolio results)")
    print("\n₹1,000-style paper portfolio")
    print(f"  accepted positions: {portfolio['accepted_positions']}")
    print(f"  max concurrent positions: {args.max_open_positions}")
    print(f"  ending cash: ₹{portfolio['ending_cash']:.2f}")
    print(f"  net P&L: ₹{portfolio['net_pnl']:.2f}")
    print(f"  return: {portfolio['return_pct']:.2f}%")
    print(f"  rejections: {portfolio['rejections']}")
    print(f"\nReports saved to: {report_dir}")
    print(f"  diagnostic breakdown rows: {len(diagnostic_rows)}")
    print(f"  diagnostic breakdowns: {report_dir / 'diagnostic_breakdowns.csv'}")
    print(f"  execution level policy: {args.execution_level_policy}")
    print(f"  exit policy: {args.exit_policy}")
    print(f"  partial exit fraction: {args.partial_exit_fraction:.2f}")
    print(f"  trailing ATR multiple: {args.trailing_atr_multiple:.2f}x")
    print(f"  trailing activation: +{args.trailing_activation_r:.2f}R")
    print(f"  intraday setup: {args.intraday_setup}")
    print(f"  intraday relative volume minimum: {args.relative_volume_min:.2f}x")
    print(f"  intraday entry cutoff (IST): {entry_cutoff_time.isoformat() if entry_cutoff_time else 'none'}")
    print("All report timestamps are displayed in IST (Asia/Kolkata); stored market data remains UTC.")
    print("No live orders were placed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
