"""Live paper-trading session (NO real orders are ever placed).

  python scripts/run_live_paper.py --replay-dir data/synthetic     # offline dry run through the live pipeline
  python scripts/run_live_paper.py --live                          # Upstox WebSocket during market hours

Live mode wires: Upstox feed -> TickProcessor/CandleAggregator -> LivePaperPipeline (same strategy code as the
backtester) -> SQLite state, Telegram/console alerts, dashboard + Excel report. Signals are labelled RESEARCH
ONLY while the profitability gate (reports/.../summary health gate) is BLOCKED.

STATUS: replay mode is covered by tests; the --live wiring has NOT been exercised against the real Upstox feed
from this environment (no network). Run replay first, then a live session with the console notifier.
"""
from __future__ import annotations

import argparse
import asyncio
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from trading_assistant.live.notifier import ConsoleNotifier, TelegramNotifier  # noqa: E402
from trading_assistant.live.pipeline import LivePaperPipeline  # noqa: E402
from trading_assistant.live.reporting import render_dashboard, write_excel_report  # noqa: E402
from trading_assistant.live.risk_guard import RiskConfig, RiskGuard  # noqa: E402
from trading_assistant.live.state_store import StateStore  # noqa: E402
from trading_assistant.live.supervisor import FeedWatchdog, supervise  # noqa: E402
from trading_assistant.live.token_check import check_token  # noqa: E402
from trading_assistant.providers.upstox.auth import load_env_file  # noqa: E402
from trading_assistant.storage.candle_csv import load_candle_directory  # noqa: E402
from trading_assistant.strategies.intraday_pullback import PullbackParams  # noqa: E402


def build_notifier():
    token, chat = os.getenv("TELEGRAM_BOT_TOKEN", ""), os.getenv("TELEGRAM_CHAT_ID", "")
    if token and chat:
        return TelegramNotifier(token, chat)
    print("Telegram not configured (TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID); using console alerts.")
    return ConsoleNotifier()


def make_pipeline(args, daily, notifier, watchdog=None):
    store = StateStore(PROJECT_ROOT / args.state_db)
    risk = RiskGuard(store, RiskConfig(), feed_is_stale=(watchdog.is_stale if watchdog else (lambda: False)),
                     research_gate_allows_buy_alerts=False)
    params = PullbackParams(rel_volume_min=args.rel_volume_min, max_cost_r=args.max_cost_r)
    return LivePaperPipeline(
        params=params, nifty50_daily=daily["NIFTY50"], nifty200_daily=daily["NIFTY200"],
        nifty200_5m=(), store=store, risk=risk, notify=notifier.send, capital=args.capital,
        risk_pct=args.risk_per_trade_pct, research_only=True), store


def run_replay(args) -> int:
    root = (PROJECT_ROOT / args.replay_dir).resolve()
    daily, five, one = (load_candle_directory(root / d) for d in ("daily", "intraday_5m", "intraday_1m"))
    notifier = ConsoleNotifier()
    pipe, store = make_pipeline(args, daily, notifier)
    stream = sorted((c for series in (five, one) for s, cs in series.items() if not s.startswith("NIFTY") for c in cs),
                    key=lambda c: (c.end_time, 0 if c.timeframe_seconds == 300 else 1, c.symbol))
    for candle in stream:
        pipe.on_candle(candle)
    pipe.flush_pending(datetime(2100, 1, 1, tzinfo=timezone.utc))
    print(render_dashboard(store, capital=args.capital, mark=pipe.mark_to_market(), kill_switch=pipe.risk.kill_switch))
    print("Excel report:", write_excel_report(PROJECT_ROOT / args.report_xlsx, store, capital=args.capital))
    return 0


async def run_live(args) -> int:  # pragma: no cover - needs network + market hours
    from trading_assistant.market.universe import load_nifty200
    from trading_assistant.providers.upstox.instruments import UpstoxInstrumentMapper
    from trading_assistant.providers.upstox.market_data import UpstoxMarketDataProvider
    from trading_assistant.streaming.candle_aggregator import CandleAggregator
    from trading_assistant.streaming.feed_health import FeedHealthMonitor
    from trading_assistant.streaming.tick_processor import TickProcessor

    load_env_file(PROJECT_ROOT / ".env")
    token = os.getenv("UPSTOX_ACCESS_TOKEN", "")
    status = check_token(token)
    notifier = build_notifier()
    if not status.ok:
        notifier.send(f"Live paper session not started: {status.message}")
        return 2
    root = (PROJECT_ROOT / args.data_dir).resolve()
    daily = load_candle_directory(root / "daily")
    five_hist, one_hist = load_candle_directory(root / "intraday_5m"), load_candle_directory(root / "intraday_1m")
    symbols = [c.symbol for c in load_nifty200(PROJECT_ROOT / "config" / "nifty200.csv")]
    watchdog = FeedWatchdog(stale_after_seconds=30, notify=notifier.send)
    pipe, store = make_pipeline(args, daily, notifier, watchdog)
    pipe.engine.warm_start({s: five_hist[s][-800:] for s in symbols if s in five_hist},
                           {s: one_hist[s][-1500:] for s in symbols if s in one_hist})
    pipe.recover_stale_position(datetime.now(timezone.utc))
    # TODO before trusting live output: top up today's bars with UpstoxHistoricalDataClient.get_intraday_candles
    # for a mid-session start (drop the still-forming last candle), and confirm the feed with scripts/run_upstox_feed.py.

    async def session() -> None:
        mapper = UpstoxInstrumentMapper(); mapper.refresh()
        provider = UpstoxMarketDataProvider(token, mapper)
        aggregator = CandleAggregator(timeframes_seconds=(1, 60, 300))
        processor = TickProcessor(aggregator, FeedHealthMonitor("upstox", stale_after_seconds=10))
        await provider.connect()
        await provider.subscribe(symbols)
        async def watch():
            while True:
                watchdog.poll(); await asyncio.sleep(5)
        task = asyncio.create_task(watch())
        try:
            async for tick in provider.stream():
                watchdog.heartbeat()
                for candle in processor.process(tick):
                    pipe.on_candle(candle)
        finally:
            task.cancel()
            await provider.disconnect()
    await supervise(session, name="live-feed", notify=notifier.send)
    print(render_dashboard(store, capital=args.capital, mark=pipe.mark_to_market()))
    write_excel_report(PROJECT_ROOT / args.report_xlsx, store, capital=args.capital, mark=pipe.mark_to_market())
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    mode = ap.add_mutually_exclusive_group(required=True)
    mode.add_argument("--replay-dir"); mode.add_argument("--live", action="store_true")
    ap.add_argument("--data-dir", default="data/historical")
    ap.add_argument("--state-db", default="data/paper_state.sqlite")
    ap.add_argument("--report-xlsx", default="reports/paper_report.xlsx")
    ap.add_argument("--capital", type=float, default=1000.0)
    ap.add_argument("--risk-per-trade-pct", type=float, default=0.5)
    ap.add_argument("--rel-volume-min", type=float, default=2.0)
    ap.add_argument("--max-cost-r", type=float, default=None)
    args = ap.parse_args()
    return run_replay(args) if args.replay_dir else asyncio.run(run_live(args))


if __name__ == "__main__":
    raise SystemExit(main())
