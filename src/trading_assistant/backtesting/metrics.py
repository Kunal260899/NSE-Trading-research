from __future__ import annotations

from math import sqrt
from statistics import mean, median, pstdev
from collections.abc import Sequence

from trading_assistant.backtesting.models import TradeResult, is_data_end_mark
from trading_assistant.strategies.common import local_date


def _rank(values: Sequence[float]) -> list[float]:
    order = sorted(range(len(values)), key=lambda index: values[index])
    ranks = [0.0] * len(values)
    cursor = 0
    while cursor < len(order):
        end = cursor + 1
        while end < len(order) and values[order[end]] == values[order[cursor]]:
            end += 1
        average_rank = ((cursor + 1) + end) / 2.0
        for position in range(cursor, end):
            ranks[order[position]] = average_rank
        cursor = end
    return ranks


def spearman_correlation(x: Sequence[float], y: Sequence[float]) -> float | None:
    if len(x) != len(y) or len(x) < 2:
        return None
    rx, ry = _rank(x), _rank(y)
    mx, my = mean(rx), mean(ry)
    covariance = sum((a - mx) * (b - my) for a, b in zip(rx, ry))
    sx = sqrt(sum((a - mx) ** 2 for a in rx))
    sy = sqrt(sum((b - my) ** 2 for b in ry))
    if sx == 0 or sy == 0:
        return None
    return covariance / (sx * sy)


def calculate_metrics(trades: Sequence[TradeResult]) -> dict[str, float | int | None]:
    ordered_all = sorted(trades, key=lambda trade: trade.candidate.entry_time)
    open_marks = [trade for trade in ordered_all if is_data_end_mark(trade.exit_reason)]
    ordered_trades = [trade for trade in ordered_all if not is_data_end_mark(trade.exit_reason)]
    returns = [trade.net_return_pct for trade in ordered_trades]
    net_pnls = [trade.net_pnl_per_share for trade in ordered_trades]
    gross_wins = sum(max(0.0, trade.gross_pnl_per_share) for trade in ordered_trades)
    gross_losses = sum(min(0.0, trade.gross_pnl_per_share) for trade in ordered_trades)
    # Use percentage returns for cross-symbol comparisons: a ₹10/share move in
    # a ₹100 stock is not equivalent to the same absolute move in a ₹2,000 stock.
    net_positive_returns = sum(max(0.0, value) for value in returns)
    net_negative_returns = sum(min(0.0, value) for value in returns)
    gross_returns = [trade.gross_return_pct for trade in ordered_trades]
    gross_positive_returns = sum(max(0.0, value) for value in gross_returns)
    gross_negative_returns = sum(min(0.0, value) for value in gross_returns)
    winners = sum(value > 0 for value in returns)
    losers = sum(value < 0 for value in returns)
    profit_factor = (
        net_positive_returns / abs(net_negative_returns)
        if net_negative_returns < 0 else (float("inf") if net_positive_returns else None)
    )
    gross_profit_factor = (
        gross_positive_returns / abs(gross_negative_returns)
        if gross_negative_returns < 0
        else (float("inf") if gross_positive_returns else None)
    )
    # A sequence of one-share, unlevered trade returns is used only as a
    # comparable signal-level drawdown proxy, not a portfolio equity curve.
    equity = peak = 1.0
    max_drawdown = 0.0
    for value in returns:
        equity *= 1.0 + value / 100.0
        peak = max(peak, equity)
        if peak > 0:
            max_drawdown = max(max_drawdown, (peak - equity) / peak * 100.0)
    benchmark_values = [t.benchmark_return_pct for t in ordered_trades if t.benchmark_return_pct is not None]
    excess_values = [
        t.net_return_pct - t.benchmark_return_pct
        for t in ordered_trades if t.benchmark_return_pct is not None
    ]
    correlation = spearman_correlation(
        [t.candidate.score for t in ordered_trades], [t.net_return_pct for t in ordered_trades]
    )
    expected_net_reward_risk = [
        trade.expected_net_reward_risk for trade in ordered_trades
        if trade.expected_net_reward_risk is not None
    ]
    standard_deviation = pstdev(returns) if len(returns) > 1 else 0.0
    sharpe = mean(returns) / standard_deviation * sqrt(len(returns)) if standard_deviation else None
    return {
        "trades": len(ordered_trades),
        "sessions": len({local_date(trade.candidate.signal_time) for trade in ordered_trades}),
        "simulated_trade_records": len(ordered_all),
        "open_at_data_end": len(open_marks),
        "open_mark_average_net_return_pct": (
            mean(trade.net_return_pct for trade in open_marks) if open_marks else None
        ),
        "wins": winners,
        "losses": losers,
        "win_rate_pct": (winners / len(ordered_trades) * 100.0) if ordered_trades else 0.0,
        "gross_profit_per_share": gross_wins,
        "gross_loss_per_share": abs(gross_losses),
        "profit_factor": profit_factor,
        "gross_profit_factor": gross_profit_factor,
        "expectancy_per_share": mean(net_pnls) if net_pnls else 0.0,
        "expectancy_per_trade_pct": mean(returns) if returns else 0.0,
        "average_net_return_pct": mean(returns) if returns else 0.0,
        "median_net_return_pct": median(returns) if returns else 0.0,
        "max_drawdown_pct": max_drawdown,
        "trade_sequence_max_drawdown_proxy_pct": max_drawdown,
        "trade_return_sharpe_non_annualized": sharpe,
        "average_benchmark_return_pct": mean(benchmark_values) if benchmark_values else None,
        "average_excess_return_pct": mean(excess_values) if excess_values else None,
        "rank_score_return_spearman": correlation,
        "average_expected_net_reward_risk": (
            mean(expected_net_reward_risk) if expected_net_reward_risk else None
        ),
    }


def compare_top_selection(
    selected: Sequence[TradeResult], qualified: Sequence[TradeResult]
) -> dict[str, float | int | None]:
    """Compare ranked top-N trades with the full pool by decision timestamp.

    Candidates are grouped by confirmation_time so later confirmations cannot
    influence earlier rankings. The hindsight-best value is diagnostic only.
    It shows how much return was left on the table within each decision-time group.
    Incomplete positions still open at the end of downloaded data are reported
    separately and excluded from completed-trade selection metrics.
    """
    selected_open = [trade for trade in selected if is_data_end_mark(trade.exit_reason)]
    qualified_open = [trade for trade in qualified if is_data_end_mark(trade.exit_reason)]
    selected_completed = [trade for trade in selected if not is_data_end_mark(trade.exit_reason)]
    qualified_completed = [trade for trade in qualified if not is_data_end_mark(trade.exit_reason)]
    selected_returns = [trade.net_return_pct for trade in selected_completed]
    qualified_returns = [trade.net_return_pct for trade in qualified_completed]
    grouped: dict[object, list[float]] = {}
    for trade in qualified_completed:
        grouped.setdefault(trade.candidate.confirmation_time, []).append(trade.net_return_pct)
    selected_by_time: dict[object, list[float]] = {}
    for trade in selected_completed:
        selected_by_time.setdefault(trade.candidate.confirmation_time, []).append(trade.net_return_pct)
    shared_times = sorted(set(grouped) & set(selected_by_time))
    oracle = [max(grouped[stamp]) for stamp in shared_times]
    selected_group_mean = [mean(selected_by_time[stamp]) for stamp in shared_times]
    all_group_mean = [mean(grouped[stamp]) for stamp in shared_times]
    group_lifts = [selected_group_mean[index] - all_group_mean[index]
                   for index in range(len(shared_times))]
    top_n_beat_groups = sum(value > 0 for value in group_lifts)
    top5_avg = mean(selected_returns) if selected_returns else None
    pool_avg = mean(qualified_returns) if qualified_returns else None
    oracle_avg = mean(oracle) if oracle else None
    return {
        "selected_trades": len(selected_completed),
        "qualified_trades": len(qualified_completed),
        "selected_open_at_data_end": len(selected_open),
        "qualified_open_at_data_end": len(qualified_open),
        "top_n_average_net_return_pct": top5_avg,
        "qualified_pool_average_net_return_pct": pool_avg,
        "top_n_lift_vs_qualified_pool_pct_points": (
            top5_avg - pool_avg if top5_avg is not None and pool_avg is not None else None
        ),
        "average_top_n_group_return_pct": (
            mean(selected_group_mean) if selected_group_mean else None
        ),
        "average_qualified_group_return_pct": (
            mean(all_group_mean) if all_group_mean else None
        ),
        "average_top_n_group_lift_pct_points": mean(group_lifts) if group_lifts else None,
        "groups_where_top_n_beat_pool": top_n_beat_groups,
        "groups_where_top_n_beat_pool_pct": (
            top_n_beat_groups / len(group_lifts) * 100.0 if group_lifts else None
        ),
        "average_hindsight_best_qualified_return_pct": oracle_avg,
        "average_gap_to_hindsight_best_pct_points": (
            oracle_avg - mean(selected_group_mean)
            if oracle_avg is not None and selected_group_mean else None
        ),
        "decision_groups_compared": len(shared_times),
    }


def compare_sequential_selection(
    selected: Sequence[TradeResult], qualified: Sequence[TradeResult]
) -> dict[str, float | int | None | str]:
    """Compare sequentially selected trades with the independent candidate pool.

    This is a descriptive comparison, not a causal estimate: candidates overlap
    in time and are not all simultaneously investable. The portfolio simulator
    separately enforces one-position-at-a-time capital constraints.
    """
    selected_completed = [trade for trade in selected if not is_data_end_mark(trade.exit_reason)]
    qualified_completed = [trade for trade in qualified if not is_data_end_mark(trade.exit_reason)]
    selected_returns = [trade.net_return_pct for trade in selected_completed]
    pool_returns = [trade.net_return_pct for trade in qualified_completed]
    selected_average = mean(selected_returns) if selected_returns else None
    pool_average = mean(pool_returns) if pool_returns else None
    wins = sum(value > 0 for value in selected_returns)
    return {
        "selection_policy": "sequential_reinvestment",
        "selected_trades": len(selected_completed),
        "qualified_trades": len(qualified_completed),
        "selected_open_at_data_end": sum(1 for t in selected if is_data_end_mark(t.exit_reason)),
        "selected_average_net_return_pct": selected_average,
        "qualified_pool_average_net_return_pct": pool_average,
        "selection_lift_vs_qualified_pool_pct_points": (
            selected_average - pool_average
            if selected_average is not None and pool_average is not None else None
        ),
        "selected_win_rate_pct": wins / len(selected_returns) * 100.0 if selected_returns else 0.0,
        "selected_score_return_spearman": spearman_correlation(
            [t.candidate.score for t in selected_completed], selected_returns
        ),
    }
