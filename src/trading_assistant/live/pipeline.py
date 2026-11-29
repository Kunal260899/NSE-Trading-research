"""Live paper-trading pipeline: completed candles in -> signals, paper positions, alerts, state out.

Exits are produced by re-running the backtest's own `simulate_candidate` on the completed 1-minute
bars since entry, so live paper results follow exactly the same fill, stop, target and cost rules
as the research simulator. One position at a time (sequential selection, best score per minute).
"""
from __future__ import annotations

import logging
from collections.abc import Callable, Sequence
from dataclasses import asdict
from datetime import datetime, time, timezone
from math import floor

from trading_assistant.backtesting.engine import _fill_price, is_data_end_mark, simulate_candidate
from trading_assistant.live.notifier import format_exit, format_signal
from trading_assistant.live.risk_guard import DataQualityMonitor, RiskGuard
from trading_assistant.live.signal_engine import LiveSignalEngine
from trading_assistant.live.state_store import StateStore
from trading_assistant.market.models import Candle
from trading_assistant.market.timezones import INDIA_TZ
from trading_assistant.strategies.intraday_pullback import PullbackParams
from trading_assistant.strategies.models import TradeCandidate

logger = logging.getLogger(__name__)
SESSION_END = time(15, 30)


def candidate_to_json(c: TradeCandidate) -> dict:
    d = asdict(c)
    for k in ("signal_time", "confirmation_time", "entry_time"):
        d[k] = d[k].isoformat()
    d["features"] = dict(c.features)
    d["reasons"] = list(c.reasons)
    return d


def candidate_from_json(d: dict) -> TradeCandidate:
    d = dict(d)
    for k in ("signal_time", "confirmation_time", "entry_time"):
        d[k] = datetime.fromisoformat(d[k])
    d["reasons"] = tuple(d["reasons"])
    return TradeCandidate(**d)


class LivePaperPipeline:
    def __init__(self, *, params: PullbackParams, nifty50_daily: Sequence[Candle], nifty200_daily: Sequence[Candle],
                 nifty200_5m: Sequence[Candle], store: StateStore, risk: RiskGuard, notify: Callable[..., object],
                 capital: float = 1000.0, risk_pct: float = 0.5, fee_bps: float = 10.0, slippage_bps: float = 5.0,
                 research_only: bool = True, engine: LiveSignalEngine | None = None) -> None:
        self.engine = engine or LiveSignalEngine(params, nifty50_daily, nifty200_daily, nifty200_5m)
        self.store, self.risk, self.notify = store, risk, notify
        self.params, self.nifty200_5m = params, tuple(nifty200_5m)
        self.capital, self.risk_pct = capital, risk_pct
        self.fee_bps, self.slip_bps = fee_bps, slippage_bps
        self.research_only = research_only
        self.quality = DataQualityMonitor(risk.config.max_price_jump_pct)
        self._pending: list[TradeCandidate] = []
        self._last_price: dict[str, float] = {}
        self.position = self._restore_position()

    # ---- state ------------------------------------------------------
    def realized_pnl(self) -> float:
        return sum(t["net_pnl"] for t in self.store.trades())

    def equity(self) -> float:
        return self.capital + self.realized_pnl()

    def _today_trades(self, now: datetime) -> list[dict]:
        day = now.astimezone(INDIA_TZ).date()
        return [t for t in self.store.trades()
                if datetime.fromisoformat(t["exit_time"]).astimezone(INDIA_TZ).date() == day]

    def _restore_position(self) -> dict | None:
        payload = self.store.load_position()
        if payload:
            payload["candidate"] = candidate_from_json(payload["candidate"])
        return payload

    def recover_stale_position(self, now: datetime) -> None:
        """After a crash: a position from an earlier session cannot still be open. Close it at the
        last price we stored (flagged) so the account never carries a ghost position."""
        if not self.position:
            return
        c = self.position["candidate"]
        if c.entry_time.astimezone(INDIA_TZ).date() < now.astimezone(INDIA_TZ).date():
            price = self.store.get(f"last_price:{c.symbol}", c.reference_price)
            self._close(now, price, "recovered_stale_session", flat_price=True)
            self.notify(f"Recovered: closed stale paper position {c.symbol} from a previous session at {price:.2f}")

    # ---- candle handling ---------------------------------------------
    def on_candle(self, candle: Candle) -> None:
        if not self.quality.accept(candle):
            return
        self._last_price[candle.symbol] = candle.close
        if candle.timeframe_seconds == 60:
            self.store.set(f"last_price:{candle.symbol}", candle.close)
        if self._pending and candle.end_time > self._pending[0].entry_time:
            self.flush_pending(candle.end_time)
        new = self.engine.on_candle(candle)
        self._pending.extend(new)
        if candle.timeframe_seconds == 60 and self.position and self.position["candidate"].symbol == candle.symbol:
            self._manage_position(candle)

    def flush_pending(self, now: datetime) -> None:
        """Decide among candidates that became actionable at the same minute (best score first)."""
        batch, self._pending = self._pending, []
        for cand in sorted(batch, key=lambda c: (-c.score, c.symbol)):
            self._decide(cand, now)

    def _decide(self, c: TradeCandidate, now: datetime) -> None:
        payload = {"features": dict(c.features), "regime": c.regime}
        fresh = self.store.record_signal(
            symbol=c.symbol, signal_time=c.signal_time.isoformat(), entry_time=c.entry_time.isoformat(),
            score=c.score, ref_price=c.reference_price, stop=c.stop_price, target=c.target_price,
            status="new", payload=payload)
        if not fresh:
            return
        def reject(status: str, detail: str) -> None:
            self.store.update_signal_status(c.symbol, c.signal_time.isoformat(), status, detail)
        if self.position:
            return reject("skipped_position_open", self.position["candidate"].symbol)
        equity = self.equity()
        decision = self.risk.check_entry(now=now, equity_start_of_day=equity - sum(
            t["net_pnl"] for t in self._today_trades(now)), trades_today=self._today_trades(now))
        if not decision.allowed:
            return reject("blocked_by_risk", "; ".join(decision.reasons))
        fee = self.fee_bps / 10_000.0
        entry_fill = _fill_price(c.reference_price, side="buy", slippage_bps=self.slip_bps)
        stop_fill = _fill_price(c.stop_price, side="sell", slippage_bps=self.slip_bps)
        unit_risk = entry_fill * (1 + fee) - stop_fill * (1 - fee)
        if unit_risk <= 0:
            return reject("invalid_risk", "non-positive unit risk")
        qty = min(floor(equity * self.risk_pct / 100.0 * c.risk_multiplier / unit_risk),
                  floor(equity / (entry_fill * (1 + fee))))
        if qty < 1:
            return reject("skipped_insufficient_capital", f"1 share needs more than the risk/cash budget (equity {equity:.0f})")
        self.position = {"candidate": c, "qty": qty, "signal_price": c.reference_price}
        self.store.save_position({"candidate": candidate_to_json(c), "qty": qty, "signal_price": c.reference_price})
        self.store.update_signal_status(c.symbol, c.signal_time.isoformat(), "taken", f"qty {qty}")
        self.notify(format_signal(symbol=c.symbol, entry=c.reference_price, stop=c.stop_price, target=c.target_price,
                                  score=c.score, qty=qty, research_only=self.research_only,
                                  regime=c.regime), dedupe_key=f"sig:{c.symbol}:{c.signal_time.isoformat()}")

    def _manage_position(self, candle: Candle) -> None:
        pos = self.position
        c: TradeCandidate = pos["candidate"]
        bars = [b for b in self.engine.one[c.symbol] if b.start_time >= c.entry_time]
        if not bars:
            return
        result = simulate_candidate(c, bars, benchmark_candles=self.nifty200_5m, fee_bps_per_side=self.fee_bps,
                                    slippage_bps_per_side=self.slip_bps)
        if result is None:
            return                                           # entry bar not complete yet
        if not is_data_end_mark(result.exit_reason):
            self._close(result.exit_time, result.exit_fill, result.exit_reason, result=result)
        elif candle.end_time.astimezone(INDIA_TZ).time().replace(tzinfo=None) >= SESSION_END or \
                candle.end_time.astimezone(INDIA_TZ).time().replace(tzinfo=None) >= time(15, 29, 30):
            self._close(result.exit_time, result.exit_fill, "session_flatten_live", result=result)

    def mark_to_market(self) -> dict | None:
        """Unrealized view of the open position (None when flat or entry bar pending)."""
        if not self.position:
            return None
        c = self.position["candidate"]
        bars = [b for b in self.engine.one[c.symbol] if b.start_time >= c.entry_time]
        res = simulate_candidate(c, bars, benchmark_candles=self.nifty200_5m, fee_bps_per_side=self.fee_bps,
                                 slippage_bps_per_side=self.slip_bps) if bars else None
        last = self._last_price.get(c.symbol, c.reference_price)
        if res is None:
            return {"symbol": c.symbol, "state": "pending_entry_bar", "last": last, "qty": self.position["qty"],
                    "stop": c.stop_price, "target": c.target_price, "unrealized": 0.0}
        return {"symbol": c.symbol, "state": "open", "last": last, "qty": self.position["qty"],
                "stop": c.stop_price, "target": c.target_price, "entry_fill": res.entry_fill,
                "unrealized": res.net_pnl_per_share * self.position["qty"]}

    def _close(self, exit_time: datetime, exit_fill: float, reason: str, *, result=None, flat_price=False) -> None:
        pos = self.position
        c: TradeCandidate = pos["candidate"]
        qty = pos["qty"]
        if result is not None:
            pnl, r, entry_fill = result.net_pnl_per_share * qty, result.net_r, result.entry_fill
        else:
            fee = self.fee_bps / 10_000.0
            entry_fill = _fill_price(c.reference_price, side="buy", slippage_bps=self.slip_bps)
            sell = _fill_price(exit_fill, side="sell", slippage_bps=self.slip_bps)
            per_share = sell * (1 - fee) - entry_fill * (1 + fee)
            pnl, r = per_share * qty, None
        slip_bps = (entry_fill / pos["signal_price"] - 1.0) * 10_000.0
        self.store.add_trade(symbol=c.symbol, entry_time=c.entry_time.isoformat(), exit_time=exit_time.isoformat(),
                             qty=qty, entry_fill=entry_fill, exit_fill=exit_fill, net_pnl=pnl, net_r=r,
                             exit_reason=reason, signal_price=pos["signal_price"], slippage_vs_signal_bps=slip_bps)
        self.position = None
        self.store.save_position(None)
        self.notify(format_exit(symbol=c.symbol, reason=reason, net_pnl=pnl, net_r=r, qty=qty))
