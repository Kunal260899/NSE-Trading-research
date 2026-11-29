"""Upstox OAuth, instrument-master and Market Data Feed V3 integration."""

from trading_assistant.providers.upstox.auth import UpstoxOAuthClient
from trading_assistant.providers.upstox.instruments import UpstoxInstrumentMapper
from trading_assistant.providers.upstox.historical import UpstoxHistoricalDataClient
from trading_assistant.providers.upstox.market_data import UpstoxMarketDataProvider

__all__ = [
    "UpstoxInstrumentMapper",
    "UpstoxHistoricalDataClient",
    "UpstoxMarketDataProvider",
    "UpstoxOAuthClient",
]
