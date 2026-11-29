from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable, Protocol, runtime_checkable

from trading_assistant.market.universe import normalize_nse_symbol


@dataclass(frozen=True, slots=True)
class ProviderInstrument:
    """Provider-specific identifier for a normalized exchange instrument.

    ``instrument_id`` may be an Upstox instrument key, a Breeze stock token,
    or another provider's identifier. Keep it opaque outside the provider
    adapter. It is not an order identifier.
    """

    provider: str
    symbol: str
    exchange: str
    instrument_id: str
    trading_symbol: str
    segment: str | None = None
    instrument_type: str = "EQ"

    def __post_init__(self) -> None:
        provider = self.provider.strip().lower()
        if not provider:
            raise ValueError("provider cannot be empty")
        object.__setattr__(self, "provider", provider)

        object.__setattr__(self, "symbol", normalize_nse_symbol(self.symbol))
        exchange = self.exchange.strip().upper()
        if not exchange:
            raise ValueError("exchange cannot be empty")
        object.__setattr__(self, "exchange", exchange)

        instrument_id = self.instrument_id.strip()
        if not instrument_id:
            raise ValueError("instrument_id cannot be empty")
        object.__setattr__(self, "instrument_id", instrument_id)

        object.__setattr__(
            self, "trading_symbol", normalize_nse_symbol(self.trading_symbol)
        )
        if self.segment is not None:
            segment = self.segment.strip().upper()
            object.__setattr__(self, "segment", segment or None)
        instrument_type = self.instrument_type.strip().upper()
        if not instrument_type:
            raise ValueError("instrument_type cannot be empty")
        object.__setattr__(self, "instrument_type", instrument_type)

    @property
    def key(self) -> tuple[str, str]:
        return (self.exchange, self.symbol)


@runtime_checkable
class InstrumentMapper(Protocol):
    """Common contract implemented by Upstox, Breeze and test adapters."""

    @property
    def provider(self) -> str:
        """Stable provider name, for example ``upstox`` or ``breeze``."""

    def resolve(
        self, symbol: str, exchange: str = "NSE"
    ) -> ProviderInstrument | None:
        """Resolve a normalized exchange symbol to a provider instrument."""

    def replace_master(self, instruments: Iterable[ProviderInstrument]) -> int:
        """Atomically replace the provider's in-memory instrument mapping."""


class InMemoryInstrumentMapper:
    """Small mapping store used by tests and provider-adapter integration.

    Provider adapters should parse their own instrument-master payloads into
    ``ProviderInstrument`` objects, then call ``replace_master``. Network
    downloads and authentication are intentionally outside this class.
    """

    def __init__(self, provider: str) -> None:
        provider = provider.strip().lower()
        if not provider:
            raise ValueError("provider cannot be empty")
        self._provider = provider
        self._instruments: dict[tuple[str, str], ProviderInstrument] = {}

    @property
    def provider(self) -> str:
        return self._provider

    def resolve(
        self, symbol: str, exchange: str = "NSE"
    ) -> ProviderInstrument | None:
        key = (exchange.strip().upper(), normalize_nse_symbol(symbol))
        return self._instruments.get(key)

    def replace_master(self, instruments: Iterable[ProviderInstrument]) -> int:
        replacement: dict[tuple[str, str], ProviderInstrument] = {}
        for instrument in instruments:
            if instrument.provider != self.provider:
                raise ValueError(
                    f"expected provider {self.provider!r}, got {instrument.provider!r}"
                )
            if instrument.key in replacement:
                raise ValueError(
                    f"duplicate provider instrument mapping: "
                    f"{instrument.exchange}:{instrument.symbol}"
                )
            replacement[instrument.key] = instrument

        # Replace only after every record has been validated.
        self._instruments = replacement
        return len(self._instruments)
