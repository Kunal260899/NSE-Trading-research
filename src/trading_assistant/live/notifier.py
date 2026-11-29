"""Telegram / console notifications that can never crash the trading loop."""
from __future__ import annotations

import html
import logging
import time as _time
from collections.abc import Callable

logger = logging.getLogger(__name__)
TELEGRAM_URL = "https://api.telegram.org/bot{token}/sendMessage"


class ConsoleNotifier:
    def __init__(self) -> None:
        self.sent: list[str] = []

    def send(self, text: str, dedupe_key: str | None = None) -> bool:
        self.sent.append(text)
        print(text)
        return True


class TelegramNotifier:
    """Minimal Bot API client. Token/chat id come from env; failures are logged, not raised."""

    def __init__(self, token: str, chat_id: str, *, session=None, min_interval_seconds: float = 1.1,
                 max_retries: int = 3, clock: Callable[[], float] = _time.monotonic,
                 sleep: Callable[[float], None] = _time.sleep) -> None:
        if not token or not chat_id:
            raise ValueError("Telegram token and chat id are required")
        if session is None:
            import requests
            session = requests.Session()
        self._session, self._token, self._chat = session, token, chat_id
        self._min_interval, self._retries = min_interval_seconds, max_retries
        self._clock, self._sleep = clock, sleep
        self._last_sent = -1e9
        self._seen: set[str] = set()
        self.failures = 0

    def send(self, text: str, dedupe_key: str | None = None) -> bool:
        if dedupe_key is not None:
            if dedupe_key in self._seen:
                return True
            self._seen.add(dedupe_key)
        wait = self._min_interval - (self._clock() - self._last_sent)
        if wait > 0:
            self._sleep(wait)
        payload = {"chat_id": self._chat, "text": text[:4000], "parse_mode": "HTML",
                   "disable_web_page_preview": True}
        for attempt in range(self._retries):
            try:
                resp = self._session.post(TELEGRAM_URL.format(token=self._token), json=payload, timeout=10)
                self._last_sent = self._clock()
                if resp.status_code == 200:
                    return True
                if resp.status_code == 429:
                    retry_after = 2.0
                    try:
                        retry_after = float(resp.json().get("parameters", {}).get("retry_after", 2))
                    except Exception:  # noqa: BLE001
                        pass
                    self._sleep(min(retry_after, 30.0))
                    continue
                logger.warning("Telegram HTTP %s", resp.status_code)   # never log the token/url
                break
            except Exception as exc:  # noqa: BLE001 - network errors must not kill the engine
                logger.warning("Telegram send failed: %s", type(exc).__name__)
                self._sleep(min(2 ** attempt, 10))
        self.failures += 1
        if dedupe_key is not None:
            self._seen.discard(dedupe_key)
        return False


def _e(value: object) -> str:
    return html.escape(str(value))


def format_signal(*, symbol: str, entry: float, stop: float, target: float, score: float, qty: int,
                  research_only: bool, regime: str) -> str:
    tag = "RESEARCH SIGNAL (paper only, gate BLOCKED - not a recommendation)" if research_only else "PAPER SIGNAL"
    risk = (entry - stop) / entry * 100
    return (f"<b>{_e(tag)}</b>\n<b>{_e(symbol)}</b> BUY ~{entry:.2f}\nStop {stop:.2f} ({risk:.2f}% risk) | "
            f"Target {target:.2f}\nScore {score:.0f} | Qty {qty} | Regime {_e(regime)}")


def format_exit(*, symbol: str, reason: str, net_pnl: float, net_r: float | None, qty: int) -> str:
    r = "n/a" if net_r is None else f"{net_r:+.2f}R"
    return f"<b>PAPER EXIT</b> {_e(symbol)} x{qty}: {_e(reason)}\nNet P&L Rs {net_pnl:+.2f} ({r})"
