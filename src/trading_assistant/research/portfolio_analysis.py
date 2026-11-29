"""Equity curve vs buy-and-hold Nifty 200, per-year comparison and concentration checks.

Pure standard library (plus optional openpyxl for the Excel workbook) so it runs in a minimal venv.
Input: the CSVs a backtest report folder already contains (paper_portfolio_fills.csv and
simulated_trades.csv) and the downloaded Nifty 200 daily candles.
"""
from __future__ import annotations

import csv
from collections import defaultdict
from datetime import date, datetime, timedelta
from math import sqrt
from pathlib import Path
from statistics import mean, pstdev


CLOSED_STATUSES = {"closed", "closed_at_backtest_end"}   # marked_to_market_at_data_end = still open


def _day(text: str) -> date:
    return datetime.fromisoformat(text.strip()).date()


def read_csv(path: str | Path) -> list[dict]:
    with Path(path).open(newline="", encoding="utf-8-sig") as fh:
        return list(csv.DictReader(fh))


def equity_points(fills: list[dict], capital: float) -> list[tuple[date, float]]:
    """Realised equity after each closed trade (by exit date). Open positions are excluded."""
    closed = sorted((f for f in fills if f.get("status", "closed") in CLOSED_STATUSES), key=lambda f: f["exit_time"])
    equity, points = capital, []
    for f in closed:
        equity += float(f["net_pnl"])
        points.append((_day(f["exit_time"]), equity))
    return points


def daily_forward_fill(points: list[tuple[date, float]], start: date, end: date, initial: float) -> list[tuple[date, float]]:
    by_day = {}
    for d, v in points:
        by_day[d] = v
    out, last, cur = [], initial, start
    while cur <= end:
        last = by_day.get(cur, last)
        out.append((cur, last))
        cur += timedelta(days=1)
    return out


def index_daily(candles, start: date, end: date, capital: float) -> list[tuple[date, float]]:
    """Buy-and-hold index value, normalised to `capital` at the first close on/after `start`."""
    closes = {}
    for c in sorted(candles, key=lambda c: c.start_time):
        closes[c.start_time.astimezone(__import__("zoneinfo").ZoneInfo("Asia/Kolkata")).date()] = c.close
    days = sorted(d for d in closes if start <= d <= end)
    if not days:
        return []
    base = closes[days[0]]
    out, last, cur = [], capital, start
    while cur <= end:
        if cur in closes:
            last = capital * closes[cur] / base
        out.append((cur, last))
        cur += timedelta(days=1)
    return out


def max_drawdown_pct(values: list[float]) -> float:
    peak, worst = float("-inf"), 0.0
    for v in values:
        peak = max(peak, v)
        worst = min(worst, v / peak - 1.0)
    return worst * 100.0


def cagr_pct(start_value: float, end_value: float, days: int) -> float:
    if days <= 0 or start_value <= 0 or end_value <= 0:
        return 0.0
    return ((end_value / start_value) ** (365.25 / days) - 1.0) * 100.0


def _weekly_returns(series: list[tuple[date, float]]) -> list[float]:
    values = [v for i, (d, v) in enumerate(series) if i % 7 == 0]
    return [b / a - 1.0 for a, b in zip(values, values[1:]) if a > 0]


def beta_alpha(strategy: list[tuple[date, float]], index: list[tuple[date, float]]) -> dict:
    s, b = _weekly_returns(strategy), _weekly_returns(index)
    n = min(len(s), len(b))
    s, b = s[:n], b[:n]
    if n < 20 or pstdev(b) == 0:
        return {"weeks": n, "beta": None, "alpha_pct_per_year": None, "correlation": None}
    mb, ms = mean(b), mean(s)
    cov = sum((x - mb) * (y - ms) for x, y in zip(b, s)) / n
    beta = cov / (pstdev(b) ** 2)
    corr = cov / (pstdev(b) * pstdev(s)) if pstdev(s) else 0.0
    return {"weeks": n, "beta": beta, "alpha_pct_per_year": (ms - beta * mb) * 52 * 100, "correlation": corr}


def yearly_comparison(strategy, index) -> list[dict]:
    rows = []
    for year in sorted({d.year for d, _ in strategy}):
        s = [v for d, v in strategy if d.year == year]
        i = [v for d, v in index if d.year == year]
        if len(s) < 2 or len(i) < 2:
            continue
        rows.append({"year": year, "strategy_return_pct": (s[-1] / s[0] - 1) * 100,
                     "index_return_pct": (i[-1] / i[0] - 1) * 100,
                     "excess_pct": (s[-1] / s[0] - i[-1] / i[0]) * 100})
    return rows


def _pf(values: list[float]) -> float | None:
    gains, losses = sum(v for v in values if v > 0), -sum(v for v in values if v < 0)
    return gains / losses if losses else None


def concentration(trades: list[dict], top_ns=(3, 5, 10)) -> dict:
    """How much do the best symbols / best trades carry? (uses net_return_pct per trade)."""
    done = [t for t in trades if "data_end" not in t["exit_reason"]]
    returns = [float(t["net_return_pct"]) for t in done]
    by_symbol: dict[str, float] = defaultdict(float)
    for t in done:
        by_symbol[t["symbol"]] += float(t["net_return_pct"])
    ranked = sorted(by_symbol, key=by_symbol.get, reverse=True)
    out = {"trades": len(done), "mean_return_pct": mean(returns), "profit_factor": _pf(returns),
           "total_return_pct_sum": sum(returns), "leave_out_top_symbols": [], "leave_out_top_trades": []}
    for n in top_ns:
        drop = set(ranked[:n])
        rest = [float(t["net_return_pct"]) for t in done if t["symbol"] not in drop]
        out["leave_out_top_symbols"].append({"dropped": n, "symbols": sorted(drop), "trades_left": len(rest),
                                             "mean_return_pct": mean(rest) if rest else None, "profit_factor": _pf(rest)})
        best = sorted(returns, reverse=True)[n:]
        out["leave_out_top_trades"].append({"dropped": n, "mean_return_pct": mean(best) if best else None,
                                            "profit_factor": _pf(best)})
    out["top5_symbol_share_of_total_pct"] = (
        sum(by_symbol[s] for s in ranked[:5]) / sum(returns) * 100 if sum(returns) else None)
    return out


def analyze(fills: list[dict], trades: list[dict], index_candles, capital: float) -> dict:
    points = equity_points(fills, capital)
    if not points:
        raise ValueError("no closed trades in the fills file")
    first_entry = min(_day(f["entry_time"]) for f in fills)
    last_exit = points[-1][0]
    strat = daily_forward_fill(points, first_entry, last_exit, capital)
    idx = index_daily(index_candles, first_entry, last_exit, capital)
    days = (last_exit - first_entry).days
    result = {
        "capital": capital, "start": first_entry, "end": last_exit, "years": days / 365.25,
        "strategy": {"end_equity": strat[-1][1], "total_return_pct": (strat[-1][1] / capital - 1) * 100,
                     "cagr_pct": cagr_pct(capital, strat[-1][1], days),
                     "max_drawdown_realised_pct": max_drawdown_pct([v for _, v in strat])},
        "yearly": yearly_comparison(strat, idx) if idx else [],
        "concentration": concentration(trades),
        "series_strategy": strat, "series_index": idx,
    }
    if idx:
        result["index"] = {"end_value": idx[-1][1], "total_return_pct": (idx[-1][1] / capital - 1) * 100,
                           "cagr_pct": cagr_pct(capital, idx[-1][1], days),
                           "max_drawdown_pct": max_drawdown_pct([v for _, v in idx])}
        result["beta_alpha"] = beta_alpha(strat, idx)
    return result


def write_workbook(path: str | Path, result: dict) -> Path:
    from openpyxl import Workbook
    from openpyxl.chart import LineChart, Reference
    wb = Workbook()
    ws = wb.active
    ws.title = "Summary"
    for key in ("capital", "start", "end", "years"):
        ws.append([key, str(result[key])])
    for section in ("strategy", "index", "beta_alpha"):
        for k, v in result.get(section, {}).items():
            ws.append([f"{section}.{k}", v])
    ws.append(["note", "Realised-equity drawdown ignores unrealised moves of open positions."])
    ys = wb.create_sheet("Yearly vs index")
    ys.append(["year", "strategy_return_pct", "index_return_pct", "excess_pct"])
    for r in result["yearly"]:
        ys.append([r["year"], r["strategy_return_pct"], r["index_return_pct"], r["excess_pct"]])
    cs = wb.create_sheet("Concentration")
    c = result["concentration"]
    cs.append(["metric", "value"])
    for k in ("trades", "mean_return_pct", "profit_factor", "total_return_pct_sum", "top5_symbol_share_of_total_pct"):
        cs.append([k, c[k]])
    cs.append([])
    cs.append(["leave out top N symbols", "trades_left", "mean_return_pct", "profit_factor", "dropped symbols"])
    for r in c["leave_out_top_symbols"]:
        cs.append([r["dropped"], r["trades_left"], r["mean_return_pct"], r["profit_factor"], ", ".join(r["symbols"])])
    cs.append([])
    cs.append(["leave out top N trades", "mean_return_pct", "profit_factor"])
    for r in c["leave_out_top_trades"]:
        cs.append([r["dropped"], r["mean_return_pct"], r["profit_factor"]])
    curve = wb.create_sheet("Equity curve")
    curve.append(["date", "strategy", "nifty200_buy_and_hold"])
    idx = dict(result["series_index"])
    for i, (d, v) in enumerate(result["series_strategy"]):
        if i % 7 == 0:
            curve.append([d, v, idx.get(d)])
    chart = LineChart()
    chart.title, chart.height, chart.width = "Strategy vs Nifty 200 buy-and-hold", 9, 20
    chart.add_data(Reference(curve, min_col=2, max_col=3, min_row=1, max_row=curve.max_row), titles_from_data=True)
    chart.set_categories(Reference(curve, min_col=1, min_row=2, max_row=curve.max_row))
    curve.add_chart(chart, "E2")
    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    wb.save(out)
    return out
