from __future__ import annotations

from dataclasses import dataclass

from trading_assistant.market.universe import normalize_nse_symbol


@dataclass(frozen=True, slots=True)
class Instrument:
    """Provider-independent NSE instrument identity.

    Provider tokens/keys deliberately do not belong here. They are stored in
    ``ProviderInstrument`` mappings so the same instrument can be used with
    different market-data vendors.
    """

    symbol: str
    exchange: str = "NSE"
    trading_symbol: str | None = None
    instrument_type: str = "EQ"
    isin: str | None = None
    company_name: str | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "symbol", normalize_nse_symbol(self.symbol))
        exchange = self.exchange.strip().upper()
        if not exchange:
            raise ValueError("exchange cannot be empty")
        object.__setattr__(self, "exchange", exchange)

        trading_symbol = self.trading_symbol or self.symbol
        object.__setattr__(
            self, "trading_symbol", normalize_nse_symbol(trading_symbol)
        )
        instrument_type = self.instrument_type.strip().upper()
        if not instrument_type:
            raise ValueError("instrument_type cannot be empty")
        object.__setattr__(self, "instrument_type", instrument_type)

        if self.isin is not None:
            isin = self.isin.strip().upper()
            object.__setattr__(self, "isin", isin or None)
        if self.company_name is not None:
            name = self.company_name.strip()
            object.__setattr__(self, "company_name", name or None)

    @property
    def key(self) -> tuple[str, str]:
        return (self.exchange, self.symbol)
