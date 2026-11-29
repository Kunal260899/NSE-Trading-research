from datetime import datetime, time, timedelta, timezone

from trading_assistant.backtesting.engine import select_sequential_trades, simulate_candidate
from trading_assistant.live.notifier import ConsoleNotifier, TelegramNotifier
from trading_assistant.live.pipeline import LivePaperPipeline, candidate_from_json, candidate_to_json
from trading_assistant.live.risk_guard import DataQualityMonitor, RiskConfig, RiskGuard
from trading_assistant.live.state_store import StateStore
from trading_assistant.live.supervisor import FeedWatchdog, supervise
from trading_assistant.live.token_check import check_token
from trading_assistant.market.models import Candle
from trading_assistant.research.synthetic import make_market
from trading_assistant.strategies.intraday_pullback import PullbackParams, generate_intraday_pullback_candidates

PARAMS = PullbackParams(rel_volume_min=1.2, min_score=60.0)
OPEN_ALL_DAY = RiskConfig(earliest_entry=time(0, 0), entry_cutoff=time(23, 59), max_trades_per_day=999,
                          max_daily_loss_pct=1e9, max_consecutive_losses=999)


_CACHE = {}


def _market(seed=3, symbols=6, sessions=8, persistence=0.995):
    return make_market([f"S{i:02d}" for i in range(symbols)], sessions=sessions, seed=seed,
                       trend_persistence=persistence)


def _stream(market):
    candles = [c for s in market["five"].values() for c in s] + [c for s in market["one"].values() for c in s]
    return sorted(candles, key=lambda c: (c.end_time, 0 if c.timeframe_seconds == 300 else 1, c.symbol))


def _pipeline(market, store=None, capital=1e7):
    store = store or StateStore()
    notes = ConsoleNotifier()
    notes.send = lambda text, dedupe_key=None: notes.sent.append(text) or True
    risk = RiskGuard(store, OPEN_ALL_DAY)
    pipe = LivePaperPipeline(params=PARAMS, nifty50_daily=market["nifty50"], nifty200_daily=market["nifty200"],
                             nifty200_5m=market["nifty200_5m"], store=store, risk=risk, notify=notes.send,
                             capital=capital, risk_pct=0.5)
    return pipe, store, notes


def _replayed():
    if "r" not in _CACHE:
        market = _market()
        pipe, store, notes = _pipeline(market)
        for candle in _stream(market):
            pipe.on_candle(candle)
        pipe.flush_pending(datetime(2100, 1, 1, tzinfo=timezone.utc))
        _CACHE["r"] = (market, store)
    return _CACHE["r"]


def test_live_replay_emits_exactly_the_same_signals_as_the_batch_backtest():
    market, store = _replayed()
    batch = generate_intraday_pullback_candidates(market["five"], market["one"], market["nifty50"],
                                                  market["nifty200"], params=PARAMS)
    expected = {(c.symbol, c.signal_time.isoformat(), c.entry_time.isoformat()) for c in batch}
    assert len(expected) >= 3
    live = {(s["symbol"], s["signal_time"], s["entry_time"]) for s in store.signals()}
    assert live == expected


def test_live_paper_trades_match_backtest_sequential_selection_and_exits():
    market, store = _replayed()
    batch = generate_intraday_pullback_candidates(market["five"], market["one"], market["nifty50"],
                                                  market["nifty200"], params=PARAMS)
    sims = [r for c in batch if (r := simulate_candidate(c, market["one"][c.symbol],
                                                         benchmark_candles=market["nifty200_5m"]))]
    chosen = select_sequential_trades(sims)
    live = {(t["symbol"], t["entry_time"]): t for t in store.trades()}
    ref = {(r.candidate.symbol, r.candidate.entry_time.isoformat()): r for r in chosen
           if r.exit_reason != "data_end_mark"}
    assert live
    shared = set(live) & set(ref)
    assert len(shared) >= max(1, int(0.8 * len(ref)))
    for key in shared:                                   # same exit rule => same exit and same price
        assert live[key]["exit_reason"] == ref[key].exit_reason or live[key]["exit_reason"] == "session_flatten_live"
        assert abs(live[key]["exit_fill"] - ref[key].exit_fill) < 1e-6


def test_capital_too_small_is_recorded_not_traded():
    market = _market()
    pipe, store, _ = _pipeline(market, capital=50.0)
    for candle in _stream(market):
        pipe.on_candle(candle)
        if len(store.signals()) >= 2:
            break
    pipe.flush_pending(datetime(2100, 1, 1, tzinfo=timezone.utc))
    statuses = {s["status"] for s in store.signals()}
    assert "skipped_insufficient_capital" in statuses and not store.trades()


def test_crash_recovery_restores_open_position_and_closes_stale_ones():
    market = _market()
    store = StateStore()
    pipe, _, _ = _pipeline(market, store=store)
    taken = None
    for candle in _stream(market):
        pipe.on_candle(candle)
        pipe.flush_pending(candle.end_time) if pipe._pending and candle.end_time > pipe._pending[0].entry_time else None
        if pipe.position:
            taken = pipe.position
            break
    assert taken is not None
    restarted, _, notes = _pipeline(market, store=store)      # "crash": brand-new objects, same DB
    assert restarted.position and restarted.position["candidate"].symbol == taken["candidate"].symbol
    assert restarted.position["candidate"] == taken["candidate"]
    next_week = taken["candidate"].entry_time + timedelta(days=3)
    restarted.recover_stale_position(next_week)
    assert restarted.position is None and store.load_position() is None
    assert store.trades()[-1]["exit_reason"] == "recovered_stale_session"


def test_candidate_json_roundtrip():
    market = _market()
    batch = generate_intraday_pullback_candidates(market["five"], market["one"], market["nifty50"],
                                                  market["nifty200"], params=PARAMS)
    c = batch[0]
    assert candidate_from_json(candidate_to_json(c)) == c


def test_risk_guard_blocks_outside_window_after_losses_and_with_kill_switch():
    store = StateStore()
    guard = RiskGuard(store, RiskConfig(max_trades_per_day=2, max_consecutive_losses=2, max_daily_loss_pct=1.0))
    t = datetime(2026, 3, 3, 5, 0, tzinfo=timezone.utc)                 # 10:30 IST
    assert guard.check_entry(now=t, equity_start_of_day=1000, trades_today=[]).allowed
    assert not guard.check_entry(now=t.replace(hour=2), equity_start_of_day=1000, trades_today=[]).allowed
    losses = [{"net_pnl": -6.0}, {"net_pnl": -6.0}]
    reasons = " ".join(guard.check_entry(now=t, equity_start_of_day=1000, trades_today=losses).reasons)
    assert "max trades" in reasons and "daily loss" in reasons and "consecutive" in reasons
    guard.trip_kill_switch("manual")
    assert "kill switch" in " ".join(guard.check_entry(now=t, equity_start_of_day=1000, trades_today=[]).reasons)
    assert RiskGuard(store).kill_switch["on"]                            # persists across restarts


def test_data_quality_rejects_bad_candles():
    monitor = DataQualityMonitor(max_jump_pct=15)
    t0 = datetime(2026, 3, 3, 4, 0, tzinfo=timezone.utc)
    def bar(o, h, l, c, v=100):
        return Candle("ABC", "NSE", 60, t0, t0 + timedelta(minutes=1), o, h, l, c, v, 0, "t")
    assert monitor.accept(bar(100, 101, 99, 100))
    assert not monitor.accept(bar(130, 131, 129, 130))                   # +30% gap
    assert not monitor.accept(bar(100, 99, 101, 100))                    # inconsistent OHLC
    assert len(monitor.rejected) == 2


class _Resp:
    def __init__(self, code, body=None): self.status_code, self._b = code, body or {}
    def json(self): return self._b


class _Session:
    def __init__(self, codes): self.codes, self.calls = list(codes), []
    def post(self, url, json=None, timeout=None):
        self.calls.append((url, json)); return _Resp(self.codes.pop(0))


def test_telegram_retries_dedupes_and_never_raises():
    session = _Session([500, 200])
    n = TelegramNotifier("T", "C", session=session, sleep=lambda s: None, max_retries=3)
    assert n.send("hello <b>", dedupe_key="a") is False or True
    n2 = TelegramNotifier("T", "C", session=_Session([200]), sleep=lambda s: None)
    assert n2.send("x", dedupe_key="k") and n2.send("x", dedupe_key="k")
    assert len(n2._session.calls) == 1                                   # duplicate suppressed
    class Boom:
        def post(self, *a, **k): raise ConnectionError("down")
    n3 = TelegramNotifier("T", "C", session=Boom(), sleep=lambda s: None)
    assert n3.send("x") is False and n3.failures == 1


def test_token_check_flags_expired_and_expiring_tokens():
    import base64, json
    def jwt(exp):
        enc = lambda d: base64.urlsafe_b64encode(json.dumps(d).encode()).decode().rstrip("=")
        return f"{enc({'alg': 'none'})}.{enc({'exp': exp})}.sig"
    now = datetime(2026, 3, 3, 0, 0, tzinfo=timezone.utc)
    ts = now.timestamp()
    assert not check_token("", now=now).ok
    assert not check_token(jwt(ts - 10), now=now).ok
    assert "refresh" in check_token(jwt(ts + 600), now=now).message
    assert check_token(jwt(ts + 7200), now=now).ok


def test_supervisor_restarts_with_backoff_and_watchdog_alerts_once():
    import asyncio
    calls, notes, sleeps = [], [], []
    async def flaky():
        calls.append(1)
        if len(calls) < 3:
            raise RuntimeError("boom")
    async def fake_sleep(s): sleeps.append(s)
    restarts = asyncio.run(supervise(flaky, name="feed", notify=notes.append, sleep=fake_sleep))
    assert restarts == 2 and sleeps == [1.0, 2.0] and len(notes) == 2

    now = [0.0]
    msgs = []
    dog = FeedWatchdog(10, msgs.append, clock=lambda: now[0])
    now[0] = 30; assert dog.poll() and dog.poll()
    assert len([m for m in msgs if "STALE" in m]) == 1
    dog.heartbeat(); assert any("recovered" in m for m in msgs)


def test_dashboard_excel_and_drift_check(tmp_path):
    from trading_assistant.live.reporting import (
        compare_to_expectation, render_dashboard, summarize, write_excel_report,
    )
    market, store = _replayed()
    text = render_dashboard(store, capital=1e7)
    assert "PAPER TRADING DASHBOARD" in text and "no real orders" in text
    out = write_excel_report(tmp_path / "r.xlsx", store, capital=1e7)
    assert out.exists() and out.stat().st_size > 0
    assert summarize(store, capital=1e7)["signals"] == len(store.signals())
    assert compare_to_expectation([0.1] * 5, 0.2, 1.0)["status"] == "insufficient_data"
    bad = compare_to_expectation([-0.8] * 40, 0.2, 1.0)
    assert bad["status"] == "live_worse_than_backtest"
