"""Research-only strategy health gate.

The gate labels historical strategy results as BLOCKED or RESEARCH_PASS. It is
not a live trading authorization. A production alert service must consume a
separately generated, out-of-sample health file before it can emit BUY alerts.
"""
from __future__ import annotations

from typing import Any

DEFAULT_HEALTH_THRESHOLDS: dict[str, float | int] = {
    "minimum_completed_trades": 100,
    "minimum_trading_sessions": 40,
    "minimum_profit_factor": 1.20,
    "minimum_expectancy_pct": 0.0,
    "minimum_selection_lift_pct_points": 0.0,
}


def evaluate_strategy_health(
    metrics: dict[str, Any],
    selection_comparison: dict[str, Any],
    *,
    thresholds: dict[str, float | int] | None = None,
) -> dict[str, Any]:
    """Fail closed when evidence is weak or net performance is negative."""
    limits = dict(DEFAULT_HEALTH_THRESHOLDS)
    if thresholds:
        limits.update(thresholds)

    failures: list[str] = []
    trades = int(metrics.get("trades") or 0)
    sessions = int(metrics.get("sessions") or 0)
    expectancy = float(metrics.get("expectancy_per_trade_pct") or 0.0)
    profit_factor = metrics.get("profit_factor")
    lift = selection_comparison.get(
        "selection_lift_vs_qualified_pool_pct_points",
        selection_comparison.get("top_n_lift_vs_qualified_pool_pct_points"),
    )

    if trades < int(limits["minimum_completed_trades"]):
        failures.append(
            f"completed trades {trades} < required {int(limits['minimum_completed_trades'])}"
        )
    if sessions < int(limits["minimum_trading_sessions"]):
        failures.append(
            f"trading sessions {sessions} < required {int(limits['minimum_trading_sessions'])}"
        )
    if expectancy <= float(limits["minimum_expectancy_pct"]):
        failures.append(
            f"expectancy {expectancy:.4f}% is not above {float(limits['minimum_expectancy_pct']):.4f}%"
        )
    if profit_factor is None or float(profit_factor) < float(limits["minimum_profit_factor"]):
        shown = "unavailable" if profit_factor is None else f"{float(profit_factor):.3f}"
        failures.append(
            f"profit factor {shown} < required {float(limits['minimum_profit_factor']):.2f}"
        )
    if lift is None or float(lift) <= float(limits["minimum_selection_lift_pct_points"]):
        shown = "unavailable" if lift is None else f"{float(lift):.4f} pp"
        failures.append(
            "selection lift " + shown + " is not positive"
        )

    return {
        "status": "BLOCKED" if failures else "RESEARCH_PASS_NOT_LIVE_APPROVAL",
        "buy_alerts_allowed": False,
        "failures": failures,
        "checks": {
            "completed_trades": trades,
            "trading_sessions": sessions,
            "expectancy_per_trade_pct": expectancy,
            "profit_factor": profit_factor,
            "selection_lift_pct_points": lift,
        },
        "thresholds": limits,
        "note": (
            "Research gate only. A separate untouched out-of-sample/walk-forward validation "
            "and live risk controls are required before any BUY alert is enabled."
        ),
    }
