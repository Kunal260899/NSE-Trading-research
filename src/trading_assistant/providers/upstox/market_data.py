from __future__ import annotations

import asyncio
import json
import logging
import uuid
from collections.abc import AsyncIterator, Sequence
from typing import Any, Callable
from urllib.request import Request, urlopen

from trading_assistant.market.models import MarketTick
from trading_assistant.providers.base import MarketDataProvider
from trading_assistant.providers.instrument_mapping import ProviderInstrument
from trading_assistant.providers.upstox.feed import parse_feed_response
from trading_assistant.providers.upstox.instruments import UpstoxInstrumentMapper

logger = logging.getLogger(__name__)

UPSTOX_MARKET_FEED_AUTHORIZE_URL = (
    "https://api.upstox.com/v3/feed/market-data-feed/authorize"
)


class UpstoxMarketDataProvider(MarketDataProvider):
    """Async Upstox Market Data Feed V3 adapter. No order API is used here."""

    name = "upstox"

    def __init__(
        self,
        access_token: str,
        instrument_mapper: UpstoxInstrumentMapper,
        *,
        mode: str = "full",
        queue_size: int = 50_000,
        reconnect_initial_seconds: float = 1.0,
        reconnect_max_seconds: float = 30.0,
        connect_timeout_seconds: float = 35.0,
        message_decoder: Callable[[bytes], Any] | None = None,
    ) -> None:
        if not access_token.strip():
            raise ValueError("Upstox access token cannot be empty")
        if mode not in {"ltpc", "full"}:
            raise ValueError("mode must be 'ltpc' or 'full'")
        if queue_size <= 0:
            raise ValueError("queue_size must be positive")
        if reconnect_initial_seconds <= 0 or reconnect_max_seconds < reconnect_initial_seconds:
            raise ValueError("invalid reconnect backoff settings")
        if connect_timeout_seconds <= 0:
            raise ValueError("connect_timeout_seconds must be positive")

        self.access_token = access_token.strip()
        self.instrument_mapper = instrument_mapper
        self.mode = mode
        self.queue_size = queue_size
        self.reconnect_initial_seconds = reconnect_initial_seconds
        self.reconnect_max_seconds = reconnect_max_seconds
        self.connect_timeout_seconds = connect_timeout_seconds
        self._message_decoder = message_decoder
        self._instruments: dict[str, ProviderInstrument] = {}
        self._ws: Any | None = None
        self._task: asyncio.Task | None = None
        self._queue: asyncio.Queue[MarketTick] = asyncio.Queue(maxsize=queue_size)
        self._connected_event = asyncio.Event()
        self._stop_event = asyncio.Event()
        self._started = False
        self.dropped_events = 0
        self.last_error: str | None = None

    @property
    def connected(self) -> bool:
        return self._connected_event.is_set()

    @property
    def subscribed_symbols(self) -> tuple[str, ...]:
        return tuple(sorted(item.symbol for item in self._instruments.values()))

    async def subscribe(self, instruments: Sequence[str]) -> None:
        """Subscribe to NSE symbols, resolving them to Upstox instrument keys."""
        new_keys: list[str] = []
        for symbol in instruments:
            mapped = self.instrument_mapper.resolve(symbol, "NSE")
            if mapped is None:
                raise ValueError(f"No Upstox NSE instrument mapping for {symbol!r}")
            if mapped.instrument_id not in self._instruments:
                self._instruments[mapped.instrument_id] = mapped
                new_keys.append(mapped.instrument_id)

        if self.connected and new_keys:
            await self._send_subscription(new_keys, method="sub")

    async def unsubscribe(self, symbols: Sequence[str]) -> None:
        keys: list[str] = []
        for symbol in symbols:
            mapped = self.instrument_mapper.resolve(symbol, "NSE")
            if mapped and mapped.instrument_id in self._instruments:
                keys.append(mapped.instrument_id)
                del self._instruments[mapped.instrument_id]
        if self.connected and keys:
            await self._send_subscription(keys, method="unsub")

    def _validate_optional_dependencies(self) -> None:
        try:
            import websockets  # noqa: F401
        except ImportError as exc:
            raise RuntimeError(
                "Missing optional dependency 'websockets'. "
                "Install with: pip install -e '.[upstox]'"
            ) from exc
        if self._message_decoder is None:
            try:
                from upstox_client.feeder.proto import MarketDataFeedV3_pb2  # noqa: F401
            except ImportError as exc:
                raise RuntimeError(
                    "Upstox Protobuf decoder is missing. "
                    "Install with: pip install -e '.[upstox]'"
                ) from exc

    async def connect(self) -> None:
        self._validate_optional_dependencies()
        if self._started:
            if self.connected:
                return
            raise RuntimeError("Upstox provider is already starting or has stopped")
        if not self._instruments:
            raise RuntimeError("Subscribe to at least one NSE symbol before connecting")

        self._started = True
        self._stop_event.clear()
        self._task = asyncio.create_task(self._connection_supervisor())
        try:
            await asyncio.wait_for(
                self._connected_event.wait(), timeout=self.connect_timeout_seconds
            )
        except TimeoutError as exc:
            await self.disconnect()
            detail = f" Last error: {self.last_error}" if self.last_error else ""
            raise ConnectionError(
                "Timed out while connecting to the Upstox market-data feed." + detail
            ) from exc

    async def _connection_supervisor(self) -> None:
        try:
            import websockets
        except ImportError as exc:
            self.last_error = "Missing optional dependency 'websockets'. Install .[upstox]."
            self._connected_event.clear()
            logger.exception(self.last_error)
            return

        backoff = self.reconnect_initial_seconds
        while not self._stop_event.is_set():
            try:
                socket_url = await asyncio.to_thread(self._get_authorized_socket_url)
                async with websockets.connect(
                    socket_url,
                    open_timeout=self.connect_timeout_seconds,
                    close_timeout=5,
                    ping_interval=20,
                    ping_timeout=20,
                    max_size=None,
                ) as websocket:
                    self._ws = websocket
                    await self._send_subscription(
                        list(self._instruments), method="sub", websocket=websocket
                    )
                    self.last_error = None
                    self._connected_event.set()
                    backoff = self.reconnect_initial_seconds
                    logger.info(
                        "Connected to Upstox market feed; subscribed to %d NSE symbols",
                        len(self._instruments),
                    )

                    async for message in websocket:
                        if not isinstance(message, bytes):
                            logger.warning("Ignoring non-binary Upstox feed message")
                            continue
                        for tick in self._decode_ticks(message):
                            self._enqueue_tick(tick)

                if not self._stop_event.is_set():
                    raise ConnectionError("Upstox WebSocket closed unexpectedly")
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # reconnect is part of the provider contract
                self.last_error = str(exc)
                logger.warning("Upstox market feed disconnected: %s", exc)
            finally:
                self._connected_event.clear()
                self._ws = None

            if not self._stop_event.is_set():
                try:
                    await asyncio.wait_for(self._stop_event.wait(), timeout=backoff)
                except TimeoutError:
                    pass
                backoff = min(backoff * 2, self.reconnect_max_seconds)

    def _get_authorized_socket_url(self) -> str:
        request = Request(
            UPSTOX_MARKET_FEED_AUTHORIZE_URL,
            headers={
                "Accept": "application/json",
                "Authorization": f"Bearer {self.access_token}",
            },
            method="GET",
        )
        with urlopen(request, timeout=20) as response:
            body = json.loads(response.read().decode("utf-8"))
        try:
            url = body["data"]["authorized_redirect_uri"]
        except (KeyError, TypeError) as exc:
            raise RuntimeError("Upstox did not return an authorized WebSocket URL") from exc
        if not isinstance(url, str) or not url.startswith("wss://"):
            raise RuntimeError("Upstox returned an invalid WebSocket URL")
        return url

    async def _send_subscription(
        self,
        instrument_keys: Sequence[str],
        *,
        method: str,
        websocket: Any | None = None,
    ) -> None:
        target = websocket or self._ws
        if target is None:
            return
        request = {
            "guid": str(uuid.uuid4()),
            "method": method,
            "data": {
                "mode": self.mode,
                "instrumentKeys": list(instrument_keys),
            },
        }
        # V3 requires the JSON subscription request to be sent as a binary frame.
        await target.send(json.dumps(request).encode("utf-8"))

    def _decode_ticks(self, message: bytes) -> tuple[MarketTick, ...]:
        response = self._decode_message(message)
        return parse_feed_response(response, self._instruments)

    def _decode_message(self, message: bytes) -> Any:
        if self._message_decoder is not None:
            return self._message_decoder(message)
        try:
            from upstox_client.feeder.proto import MarketDataFeedV3_pb2
        except ImportError as exc:
            raise RuntimeError(
                "Upstox Protobuf decoder is missing. Install the optional dependencies "
                "with: pip install -e '.[upstox]'"
            ) from exc

        response = MarketDataFeedV3_pb2.FeedResponse()
        response.ParseFromString(message)
        return response

    def _enqueue_tick(self, tick: MarketTick) -> None:
        if self._queue.full():
            # Preserve the freshest prices but make every local data loss visible.
            try:
                self._queue.get_nowait()
            except asyncio.QueueEmpty:
                pass
            self.dropped_events += 1
            logger.error(
                "Upstox tick queue is full; dropped %d older event(s)",
                self.dropped_events,
            )
        self._queue.put_nowait(tick)

    async def stream(self) -> AsyncIterator[MarketTick]:
        if not self._started:
            raise RuntimeError("Call connect() before consuming the market-data stream")
        while True:
            if self._stop_event.is_set() and self._queue.empty():
                return
            try:
                tick = await asyncio.wait_for(self._queue.get(), timeout=0.5)
            except TimeoutError:
                continue
            yield tick

    async def disconnect(self) -> None:
        self._stop_event.set()
        self._connected_event.clear()
        websocket = self._ws
        if websocket is not None:
            try:
                await websocket.close()
            except Exception:
                logger.debug("Error while closing Upstox WebSocket", exc_info=True)
        task = self._task
        self._task = None
        if task is not None:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        self._ws = None
        self._started = False
