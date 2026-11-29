from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime


@dataclass(frozen=True, slots=True)
class TradeCandidate:
    strategy: str
    symbol: str
    signal_time: datetime
    confirmation_time: datetime
    entry_time: datetime
    reference_price: float
    stop_price: float
    target_price: float
    score: float
    risk_reward: float
    regime: str
    risk_multiplier: float
    reasons: tuple[str, ...]
    atr_value: float = 0.0
    setup_variant: str = "standard"
    # Numeric entry-time features for research/diagnostics. Excluded from
    # equality/hash so candidates stay hashable and comparable as before.
    features: Mapping[str, float] = field(default_factory=dict, compare=False, hash=False)

    def __post_init__(self) -> None:
        if self.strategy not in {"intraday", "swing"}:
            raise ValueError("strategy must be intraday or swing")
        if not self.symbol:
            raise ValueError("symbol cannot be empty")
        if not (0 < self.stop_price < self.reference_price < self.target_price):
            raise ValueError("candidate prices must satisfy stop < entry < target")
        if not 0 <= self.score <= 100:
            raise ValueError("score must be between 0 and 100")
        if self.risk_reward <= 0:
            raise ValueError("risk_reward must be positive")


@dataclass(frozen=True, slots=True)
class ScoredSetup:
    strategy: str
    symbol: str
    signal_time: datetime
    score: float
    qualified: bool
    reasons: tuple[str, ...]
    rejection_reasons: tuple[str, ...] = ()
