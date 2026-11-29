from __future__ import annotations

import gzip
import json
import re
from collections.abc import Iterable, Mapping
from urllib.request import Request, urlopen

from trading_assistant.providers.instrument_mapping import (
    InMemoryInstrumentMapper,
    ProviderInstrument,
)

UPSTOX_NSE_INSTRUMENTS_URL = (
    "https://assets.upstox.com/market-quote/instruments/exchange/NSE.json.gz"
)


def _records(payload: bytes | str) -> list[Mapping[str, object]]:
    if isinstance(payload, bytes):
        if payload.startswith(b"\x1f\x8b"):
            payload = gzip.decompress(payload)
        text = payload.decode("utf-8-sig")
    else:
        text = payload.lstrip("\ufeff")
    document = json.loads(text)
    if isinstance(document, list):
        rows = document
    elif isinstance(document, dict):
        rows = document.get("data") or document.get("instruments")
    else:
        rows = None
    if not isinstance(rows, list):
        raise ValueError("Upstox NSE instrument master must contain a JSON array")
    return [row for row in rows if isinstance(row, Mapping)]


def _compact(value: str) -> str:
    return re.sub(r"[^A-Z0-9]", "", value.upper())


class UpstoxInstrumentMapper(InMemoryInstrumentMapper):
    """Map NSE equities and benchmark indices using the official BOD master."""

    def __init__(self) -> None:
        super().__init__("upstox")
        self._index_keys: dict[str, str] = {}

    @staticmethod
    def parse_master(payload: bytes | str) -> tuple[ProviderInstrument, ...]:
        instruments: list[ProviderInstrument] = []
        for row_number, record in enumerate(_records(payload), start=1):
            if (
                str(record.get("exchange", "")).upper() != "NSE"
                or str(record.get("segment", "")).upper() != "NSE_EQ"
                or str(record.get("instrument_type", "")).upper() not in {"EQ", "BE"}
            ):
                continue
            symbol = str(record.get("trading_symbol") or "").strip()
            instrument_key = str(record.get("instrument_key") or "").strip()
            if not symbol or not instrument_key:
                continue
            try:
                instruments.append(
                    ProviderInstrument(
                        provider="upstox",
                        symbol=symbol,
                        exchange="NSE",
                        instrument_id=instrument_key,
                        trading_symbol=symbol,
                        segment="NSE_EQ",
                        instrument_type=str(record.get("instrument_type") or "EQ"),
                    )
                )
            except (TypeError, ValueError) as exc:
                raise ValueError(f"Invalid NSE equity instrument at row {row_number}: {exc}") from exc
        if not instruments:
            raise ValueError("No NSE equity instruments found in Upstox master")
        return tuple(instruments)

    @staticmethod
    def parse_index_keys(payload: bytes | str) -> dict[str, str]:
        """Build aliases for NSE indices; do not guess provider instrument keys."""
        result: dict[str, str] = {}
        for record in _records(payload):
            if (
                str(record.get("exchange", "")).upper() != "NSE"
                or str(record.get("segment", "")).upper() != "NSE_INDEX"
                or str(record.get("instrument_type", "")).upper() != "INDEX"
            ):
                continue
            key = str(record.get("instrument_key") or "").strip()
            if not key:
                continue
            aliases = (
                record.get("name"),
                record.get("trading_symbol"),
                record.get("short_name"),
            )
            for alias in aliases:
                if alias:
                    normalized = _compact(str(alias))
                    if normalized:
                        result[normalized] = key
        return result

    def refresh(self, *, timeout_seconds: float = 30.0) -> int:
        if timeout_seconds <= 0:
            raise ValueError("timeout_seconds must be positive")
        request = Request(
            UPSTOX_NSE_INSTRUMENTS_URL,
            headers={
                "User-Agent": "NSE-Trading-Assistant/0.1 (+market-data research)",
                "Accept": "application/gzip, application/json, */*",
            },
        )
        with urlopen(request, timeout=timeout_seconds) as response:
            payload = response.read()
        equities = self.parse_master(payload)
        indexes = self.parse_index_keys(payload)
        count = self.replace_master(equities)
        self._index_keys = indexes
        return count

    def resolve_index(self, name: str) -> str | None:
        """Resolve aliases such as NIFTY50 / Nifty 50 to a verified instrument key."""
        return self._index_keys.get(_compact(name))

    def resolve_universe(self, symbols: Iterable[str]) -> tuple[ProviderInstrument, ...]:
        resolved: list[ProviderInstrument] = []
        missing: list[str] = []
        for symbol in symbols:
            instrument = self.resolve(symbol, "NSE")
            if instrument is None:
                missing.append(symbol)
            else:
                resolved.append(instrument)
        if missing:
            raise ValueError(
                "Upstox instrument master is missing configured NSE symbols: "
                + ", ".join(sorted(set(missing)))
            )
        return tuple(resolved)
