"""Daily swing watchlist + forward paper tracker.

Because the swing generator and simulator are deterministic and causal, the tracker is a replay of
the backtest from a *frozen start date and frozen parameters* on the latest data. Each run:
  1. regenerates signals/trades since `start_date` (same code as the backtests),
  2. applies the whole-share paper portfolio (risk sizing, slots, cash),
  3. lists tomorrow's WATCHLIST (stocks that passed the daily rules, awaiting hourly confirmation),
  4. records every signal the first time it is seen (audit trail: proves it was known in advance).
Forward results are the only evidence not shaped by our research choices.
"""
from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import date, datetime, timezone
from pathlib import Path
from statistics import mean, pstdev

from trading_assistant.backtesting.engine import is_data_end_mark, simulate_paper_portfolio
from trading_assistant.live.reporting import compare_to_expectation
from trading_assistant.research.swing_runner import simulate_swing
from trading_assistant.strategies.common import local_date
from trading_assistant.strategies.swing import SwingParams
from trading_assistant.strategies.swing_diagnostics import swing_funnel

SCHEMA = """CREATE TABLE IF NOT EXISTS seen (
  kind TEXT NOT NULL, symbol TEXT NOT NULL, signal_date TEXT NOT NULL, first_seen_at TEXT NOT NULL,
  detail TEXT, PRIMARY KEY (kind, symbol, signal_date));
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);"""


@dataclass
class TrackerResult:
    as_of: date | None
    watchlist: list[dict]
    open_positions: list[dict]
    closed_trades: list[dict]
    new_signals: list[str]
    summary: dict


def run_tracker(market: dict, *, db_path: str | Path, start_date: date, capital: float, risk_pct: float = 0.5,
                max_positions: int = 5, params: SwingParams | None = None, fee_bps: float = 10.0,
                slippage_bps: float = 5.0, expected_mean_r: float | None = None,
                expected_sd_r: float | None = None, now: datetime | None = None) -> TrackerResult:
    params = params or SwingParams()
    now = now or datetime.now(timezone.utc)
    db = sqlite3.connect(str(db_path))
    db.executescript(SCHEMA)
    frozen = db.execute("SELECT value FROM meta WHERE key='start_date'").fetchone()
    if frozen and frozen[0] != start_date.isoformat():
        raise ValueError(f"tracker was started on {frozen[0]}; refusing to change start date to {start_date} "
                         "(moving it would hide results). Use a new --state-db for a new experiment.")
    db.execute("INSERT OR IGNORE INTO meta(key,value) VALUES('start_date',?)", (start_date.isoformat(),))
    db.execute("INSERT OR IGNORE INTO meta(key,value) VALUES('params',?)", (repr(params),))
    stored_params = db.execute("SELECT value FROM meta WHERE key='params'").fetchone()[0]
    if stored_params != repr(params):
        raise ValueError("strategy parameters differ from those the tracker was started with; "
                         "use a new --state-db for a new experiment.")

    report = simulate_swing(market, params, {}, fee_bps=fee_bps, slippage_bps=slippage_bps,
                            max_open_positions=max_positions, start=start_date, end=None)
    selected = report["trades"]["swing"]
    portfolio = simulate_paper_portfolio(selected, starting_capital=capital, risk_per_trade_pct=risk_pct,
                                         max_open_positions=max_positions, fee_bps_per_side=fee_bps,
                                         slippage_bps_per_side=slippage_bps)
    by_key = {(t.candidate.symbol, t.candidate.entry_time): t for t in selected}
    closed, opened = [], []
    for fill in portfolio["fills"]:
        trade = by_key.get((fill.symbol, fill.entry_time))
        row = {"symbol": fill.symbol, "entry_time": fill.entry_time.isoformat(), "qty": fill.quantity,
               "entry_price": round(fill.entry_price, 2), "net_pnl": round(fill.net_pnl, 2),
               "stop": round(trade.candidate.stop_price, 2) if trade else None,
               "target": round(trade.candidate.target_price, 2) if trade else None,
               "net_r": trade.net_r if trade else None, "score": trade.candidate.score if trade else None}
        if fill.status.startswith("marked_to_market"):
            opened.append({**row, "last_mark": round(fill.exit_price, 2), "unrealized": row.pop("net_pnl")})
        else:
            closed.append({**row, "exit_time": fill.exit_time.isoformat(), "exit_price": round(fill.exit_price, 2),
                           "exit_reason": trade.exit_reason if trade else ""})

    daily_dates = [local_date(c.start_time) for series in market["daily"].values() for c in series[-1:]]
    as_of = max(daily_dates) if daily_dates else None
    watch = []
    if as_of:
        funnel = swing_funnel(market["daily"], market["hourly"], market["nifty50"], market["nifty200"],
                              start_date=as_of, end_date=as_of, minimum_score=params.min_score,
                              minimum_reward_risk=params.target_r, relative_volume_min=params.rel_volume_min,
                              include_latest=True)
        watch = [r for r in funnel["rows"] if r["stage_reached"].startswith("WATCHLIST")]

    new_signals = []
    stamp = now.isoformat()
    for kind, symbol, sig_date, detail in (
        [("signal", t.candidate.symbol, local_date(t.candidate.signal_time).isoformat(),
          f"entry~{t.candidate.reference_price:.2f} stop {t.candidate.stop_price:.2f} target {t.candidate.target_price:.2f}")
         for t in selected] +
        [("watch", r["symbol"], r["signal_date"], f"score {r.get('score')} close {r['close']}") for r in watch]
    ):
        cur = db.execute("INSERT OR IGNORE INTO seen(kind,symbol,signal_date,first_seen_at,detail) VALUES(?,?,?,?,?)",
                         (kind, symbol, sig_date, stamp, detail))
        if cur.rowcount:
            new_signals.append(f"{kind.upper()} {symbol} {sig_date}: {detail}")
    db.commit()
    db.close()

    rs = [t["net_r"] for t in closed if t["net_r"] is not None]
    unreal = sum(o["unrealized"] for o in opened)
    summary = {
        "capital": capital, "start_date": start_date.isoformat(), "closed_trades": len(closed),
        "realised_pnl": sum(t["net_pnl"] for t in closed), "unrealised_pnl": unreal,
        "equity_incl_unrealised": capital + sum(t["net_pnl"] for t in closed) + unreal,
        "win_rate": (sum(t["net_pnl"] > 0 for t in closed) / len(closed)) if closed else None,
        "mean_r": mean(rs) if rs else None, "rejections": portfolio["rejections"],
    }
    if expected_mean_r is not None and rs:
        summary["vs_backtest"] = compare_to_expectation(rs, expected_mean_r, expected_sd_r or (pstdev(rs) or 1.0))
    return TrackerResult(as_of, watch, opened, closed, new_signals, summary)
