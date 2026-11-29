from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from trading_assistant.strategies.models import TradeCandidate


@dataclass(frozen=True, slots=True)
class ExitLeg:
    """One realized or marked portion of a trade exit, expressed as a fraction of one share."""

    fraction: float
    exit_time: datetime
    raw_price: float
    exit_fill: float
    reason: str


@dataclass(frozen=True, slots=True)
class TradeResult:
    candidate: TradeCandidate
    exit_time: datetime
    entry_fill: float
    exit_fill: float
    gross_pnl_per_share: float
    net_pnl_per_share: float
    gross_return_pct: float
    net_return_pct: float
    exit_reason: str
    benchmark_return_pct: float | None = None
    planned_target_price: float | None = None
    expected_net_reward_risk: float | None = None
    execution_level_policy: str = "cost-aware"
    exit_policy: str = "fixed_1_5r"
    exit_legs: tuple[ExitLeg, ...] = ()
    active_target_price: float | None = None
    first_scale_price: float | None = None
    first_scale_r: float | None = None
    trailing_activation_r: float | None = None
    trailing_atr_multiple: float | None = None
    partial_exit_fraction: float | None = None
    net_risk_per_share: float = 0.0

    @property
    def net_r(self) -> float | None:
        """Net result in units of initial all-in risk (entry+costs to stop+costs)."""
        if self.net_risk_per_share <= 0:
            return None
        return self.net_pnl_per_share / self.net_risk_per_share


@dataclass(frozen=True, slots=True)
class PortfolioFill:
    symbol: str
    strategy: str
    entry_time: datetime
    exit_time: datetime
    quantity: int
    entry_price: float
    exit_price: float
    net_pnl: float
    ending_cash: float
    status: str
    exit_policy: str = "fixed_1_5r"


@dataclass(frozen=True, slots=True)
class BacktestMetrics:
    trades: int
    wins: int
    losses: int
    win_rate_pct: float
    gross_profit_per_share: float
    gross_loss_per_share: float
    profit_factor: float | None
    expectancy_per_share: float
    average_net_return_pct: float
    median_net_return_pct: float
    max_drawdown_pct: float
    trade_return_sharpe_non_annualized: float | None
    average_benchmark_return_pct: float | None
    average_excess_return_pct: float | None
    rank_score_return_spearman: float | None


def is_data_end_mark(exit_reason: str) -> bool:
    """Return true for a trade whose final remaining tranche is only marked at data end."""
    return exit_reason.endswith("data_end_mark")
