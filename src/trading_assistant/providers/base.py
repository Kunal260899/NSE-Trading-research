from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import AsyncIterator, Sequence

from trading_assistant.market.models import MarketTick


class MarketDataProvider(ABC):
    """Provider contract. Implementations must never place or modify orders."""

    name: str

    @abstractmethod
    async def connect(self) -> None:
        """Authenticate and establish a market-data connection."""

    @abstractmethod
    async def subscribe(self, instruments: Sequence[str]) -> None:
        """Subscribe to market-data instruments, not order/trading channels."""

    @abstractmethod
    def stream(self) -> AsyncIterator[MarketTick]:
        """Yield normalized market events."""

    @abstractmethod
    async def disconnect(self) -> None:
        """Close the market-data connection cleanly."""
