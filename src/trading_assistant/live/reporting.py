"""Terminal dashboard, Excel report and live-vs-backtest drift check for the paper account."""
from __future__ import annotations

from math import sqrt
from pathlib import Path
from statistics import mean, pstdev

from trading_assistant.live.state_store import StateStore


def compare_to_expectation(live_r: list[float], expected_mean_r: float, expected_sd_r: float,
                           *, min_trades: int = 20) -> dict:
    """Is live paper performance consistent with what the backtest promised?"""
    n = len(live_r)
    if n < min_trades:
        return {"status": "insufficient_data", "n": n, "needed": min_trades}
    live_mean = mean(live_r)
    se = (expected_sd_r or pstdev(live_r) or 1.0) / sqrt(n)
    z = (live_mean - expected_mean_r) / se
    status = "consistent" if z > -2.0 else "live_worse_than_backtest"
    return {"status": status, "n": n, "live_mean_r": live_mean, "expected_mean_r": expected_mean_r, "z": z}


def summarize(store: StateStore, *, capital: float) -> dict:
    trades = store.trades()
    pnl = sum(t["net_pnl"] for t in trades)
    rs = [t["net_r"] for t in trades if t["net_r"] is not None]
    slips = [t["slippage_vs_signal_bps"] for t in trades if t["slippage_vs_signal_bps"] is not None]
    wins = [t for t in trades if t["net_pnl"] > 0]
    gross_win = sum(t["net_pnl"] for t in wins)
    gross_loss = -sum(t["net_pnl"] for t in trades if t["net_pnl"] < 0)
    signals = store.signals()
    statuses: dict[str, int] = {}
    for s in signals:
        statuses[s["status"]] = statuses.get(s["status"], 0) + 1
    return {"capital": capital, "equity": capital + pnl, "net_pnl": pnl, "return_pct": pnl / capital * 100.0,
            "trades": len(trades), "win_rate": len(wins) / len(trades) if trades else None,
            "profit_factor": (gross_win / gross_loss) if gross_loss else None,
            "mean_r": mean(rs) if rs else None, "avg_entry_slippage_bps": mean(slips) if slips else None,
            "signals": len(signals), "signal_outcomes": statuses}


def render_dashboard(store: StateStore, *, capital: float, mark: dict | None = None,
                     kill_switch: dict | None = None) -> str:
    s = summarize(store, capital=capital)
    f = lambda v, fmt: "n/a" if v is None else format(v, fmt)
    lines = [
        "=== PAPER TRADING DASHBOARD (no real orders) ===",
        f"Equity Rs {s['equity']:.2f} | Net P&L Rs {s['net_pnl']:+.2f} ({s['return_pct']:+.2f}%) | trades {s['trades']}",
        f"Win rate {f(s['win_rate'], '.0%')} | PF {f(s['profit_factor'], '.2f')} | mean R {f(s['mean_r'], '+.2f')} | "
        f"avg entry slippage {f(s['avg_entry_slippage_bps'], '+.1f')} bps",
    ]
    if kill_switch and kill_switch.get("on"):
        lines.append(f"!! KILL SWITCH ON: {kill_switch['reason']}")
    if mark:
        lines.append(f"OPEN {mark['symbol']} x{mark['qty']} [{mark['state']}] last {mark['last']:.2f} | "
                     f"stop {mark['stop']:.2f} target {mark['target']:.2f} | unrealized Rs {mark['unrealized']:+.2f}")
    else:
        lines.append("OPEN: none")
    lines.append(f"Signals {s['signals']}: {s['signal_outcomes']}")
    for t in store.trades()[-5:]:
        lines.append(f"  {t['symbol']:<12} {t['exit_reason']:<22} Rs {t['net_pnl']:+7.2f} "
                     f"{'' if t['net_r'] is None else format(t['net_r'], '+.2f') + 'R'}")
    return "\n".join(lines)


def write_excel_report(path: str | Path, store: StateStore, *, capital: float, mark: dict | None = None) -> Path:
    from openpyxl import Workbook
    from openpyxl.styles import Font
    wb = Workbook()
    ws = wb.active
    ws.title = "Summary"
    for key, value in summarize(store, capital=capital).items():
        ws.append([key, str(value) if isinstance(value, dict) else value])
    ws.append(["note", "Paper trading only. No real orders are placed."])
    ws2 = wb.create_sheet("Open position")
    if mark:
        for k, v in mark.items():
            ws2.append([k, v])
    else:
        ws2.append(["status", "flat"])
    for title, rows in (("Trades", store.trades()), ("Signals", store.signals())):
        sheet = wb.create_sheet(title)
        if rows:
            sheet.append(list(rows[0]))
            for cell in sheet[1]:
                cell.font = Font(bold=True)
            for row in rows:
                sheet.append(list(row.values()))
    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    wb.save(out)
    return out
