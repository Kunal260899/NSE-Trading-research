from __future__ import annotations

import hashlib
from collections import defaultdict
from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace
from datetime import date, datetime, time, timedelta
from math import floor, isfinite
from typing import Any

from trading_assistant.backtesting.metrics import (
    calculate_metrics, compare_top_selection, compare_sequential_selection,
)
from trading_assistant.backtesting.models import ExitLeg, PortfolioFill, TradeResult, is_data_end_mark
from trading_assistant.market.models import Candle
from trading_assistant.strategies.models import TradeCandidate
from trading_assistant.strategies.ranking import select_top_n
from trading_assistant.strategies.intraday import generate_intraday_candidates
from trading_assistant.strategies.intraday_pullback import PullbackParams, generate_intraday_pullback_candidates
from trading_assistant.strategies.swing import SwingParams, generate_swing_candidates
from trading_assistant.strategies.common import INDIA_TZ, local_date


def _price_at_or_before(candles: Sequence[Candle], timestamp: datetime) -> float | None:
    """Last close that was actually available by `timestamp`.

    Comparing `start_time` is a look-ahead bug for daily bars: a daily candle
    starts before its closing price is known. Use its end_time instead.
    """
    price = None
    for candle in candles:
        if candle.end_time > timestamp:
            break
        price = candle.close
    return price


def _benchmark_return(
    benchmark: Sequence[Candle], entry_time: datetime, exit_time: datetime
) -> float | None:
    start = _price_at_or_before(benchmark, entry_time)
    end = _price_at_or_before(benchmark, exit_time)
    if start is None or end is None or start <= 0:
        return None
    return (end / start - 1.0) * 100.0


def _fill_price(raw_price: float, *, side: str, slippage_bps: float) -> float:
    impact = slippage_bps / 10_000.0
    return raw_price * (1.0 + impact if side == "buy" else 1.0 - impact)


def _raw_price_for_net_reward(
    entry_cash_outflow: float,
    net_risk_per_share: float,
    reward_multiple: float,
    *,
    fee_rate: float,
    slippage_bps_per_side: float,
) -> float:
    """Raw sell trigger that realizes a requested net reward multiple after costs."""
    if reward_multiple <= 0 or not 0 <= fee_rate < 1:
        raise ValueError("invalid reward multiple or fee rate")
    sell_slippage_factor = 1.0 - slippage_bps_per_side / 10_000.0
    if sell_slippage_factor <= 0:
        raise ValueError("sell-side slippage must be below 10000 bps")
    required_net_inflow = entry_cash_outflow + reward_multiple * net_risk_per_share
    required_sell_fill = required_net_inflow / (1.0 - fee_rate)
    return required_sell_fill / sell_slippage_factor


def simulate_candidate(
    candidate: TradeCandidate,
    execution_candles: Sequence[Candle],
    *,
    benchmark_candles: Sequence[Candle] = (),
    fee_bps_per_side: float = 10.0,
    slippage_bps_per_side: float = 5.0,
    max_holding_minutes: int = 360,
    max_holding_sessions: int = 20,
    execution_level_policy: str = "cost-aware",
    exit_policy: str = "fixed_1_5r",
    partial_exit_fraction: float = 0.5,
    trailing_atr_multiple: float = 2.0,
    trailing_activation_r: float = 1.0,
    no_progress_minutes: int | None = None,
    no_progress_r: float = 0.5,
) -> TradeResult | None:
    """Simulate a long trade with fixed, partial-and-trailing, or ATR-trailing exits.

    OHLC ambiguity is handled conservatively: stops are evaluated before profit
    triggers on each bar. Any newly calculated trailing stop becomes active only
    on the next completed bar, avoiding use of the current bar's high to stop out
    within that same bar.

    Partial exits are represented as weighted per-share exit legs. Portfolio
    simulation later allocates whole shares to those legs; with one share, the
    partial tranche rounds to zero and the whole share follows the runner exit.
    """
    valid_exit_policies = {"fixed_1_5r", "partial_1r_atr_trail", "atr_trailing_1r"}
    if execution_level_policy not in {"cost-aware", "legacy"}:
        raise ValueError("execution_level_policy must be 'cost-aware' or 'legacy'")
    if exit_policy not in valid_exit_policies:
        raise ValueError(f"exit_policy must be one of {sorted(valid_exit_policies)}")
    if not 0 < partial_exit_fraction < 1:
        raise ValueError("partial_exit_fraction must be between 0 and 1")
    if trailing_atr_multiple <= 0 or trailing_activation_r <= 0:
        raise ValueError("trailing ATR multiple and activation R must be positive")
    if no_progress_minutes is not None and (no_progress_minutes < 1 or no_progress_r <= 0):
        raise ValueError("no_progress_minutes must be >= 1 and no_progress_r positive")

    fee_rate = fee_bps_per_side / 10_000.0
    if fee_rate >= 1.0 or slippage_bps_per_side >= 10_000:
        raise ValueError("fee and slippage must each be less than 10000 bps per side")

    bars = tuple(execution_candles)
    entry_index = next(
        (index for index, bar in enumerate(bars) if bar.start_time == candidate.entry_time),
        None,
    )
    if entry_index is None:
        return None

    if exit_policy != "fixed_1_5r" and candidate.atr_value <= 0:
        # Adaptive policies cannot be simulated honestly without an ATR known at entry.
        return None

    entry_bar = bars[entry_index]
    entry_fill = _fill_price(entry_bar.open, side="buy", slippage_bps=slippage_bps_per_side)
    planned_target_price = candidate.target_price
    effective_candidate = candidate

    stop_fill_for_risk = _fill_price(
        candidate.stop_price, side="sell", slippage_bps=slippage_bps_per_side
    )
    entry_cash_outflow = entry_fill * (1.0 + fee_rate)
    stop_cash_inflow = stop_fill_for_risk * (1.0 - fee_rate)
    expected_net_risk = entry_cash_outflow - stop_cash_inflow
    if expected_net_risk <= 0 or not isfinite(expected_net_risk):
        return None

    active_target_price: float | None = None
    first_scale_price: float | None = None
    expected_net_reward_risk: float | None = None
    one_r_trigger: float | None = None

    if exit_policy == "fixed_1_5r":
        if execution_level_policy == "cost-aware":
            adjusted_target = _raw_price_for_net_reward(
                entry_cash_outflow, expected_net_risk, candidate.risk_reward,
                fee_rate=fee_rate, slippage_bps_per_side=slippage_bps_per_side,
            )
            if not isfinite(adjusted_target) or adjusted_target <= entry_fill:
                return None
            effective_candidate = replace(candidate, target_price=adjusted_target)
            expected_net_reward_risk = candidate.risk_reward
        else:
            target_fill_for_risk = _fill_price(
                candidate.target_price, side="sell", slippage_bps=slippage_bps_per_side
            )
            expected_net_reward = target_fill_for_risk * (1.0 - fee_rate) - entry_cash_outflow
            expected_net_reward_risk = expected_net_reward / expected_net_risk
        active_target_price = effective_candidate.target_price
    else:
        one_r_trigger = _raw_price_for_net_reward(
            entry_cash_outflow, expected_net_risk, trailing_activation_r,
            fee_rate=fee_rate, slippage_bps_per_side=slippage_bps_per_side,
        )
        if not isfinite(one_r_trigger) or one_r_trigger <= entry_fill:
            return None
        if exit_policy == "partial_1r_atr_trail":
            first_scale_price = one_r_trigger
            active_target_price = one_r_trigger
            # The runner has no fixed target, so a single trade-level expected
            # reward/risk cannot be stated. Record the first scale-out R separately.

    active_stop = candidate.stop_price
    break_even_stop = _raw_price_for_net_reward(
        entry_cash_outflow, 0.0, 1.0,
        fee_rate=fee_rate, slippage_bps_per_side=slippage_bps_per_side,
    )
    entry_day = local_date(entry_bar.start_time)
    max_sessions = max_holding_sessions if candidate.strategy == "swing" else None
    max_exit_time = candidate.entry_time + timedelta(minutes=max_holding_minutes)
    holding_limit_reached = False
    eligible: list[Candle] = []
    sessions: set[date] = set()
    for bar in bars[entry_index:]:
        day = local_date(bar.start_time)
        if candidate.strategy == "intraday":
            if day != entry_day:
                break
            if bar.start_time >= max_exit_time:
                holding_limit_reached = True
                break
        if candidate.strategy == "swing":
            if day not in sessions and len(sessions) >= int(max_sessions or 20):
                holding_limit_reached = True
                break
            sessions.add(day)
        eligible.append(bar)
    if not eligible:
        return None

    exit_legs: list[ExitLeg] = []
    remaining_fraction = 1.0
    partial_taken = False
    trail_active = False
    highest_high = entry_bar.high
    max_high_seen = entry_bar.low
    progress_price = (
        _raw_price_for_net_reward(
            entry_cash_outflow, expected_net_risk, no_progress_r,
            fee_rate=fee_rate, slippage_bps_per_side=slippage_bps_per_side,
        ) if no_progress_minutes is not None else None
    )
    exit_reason: str | None = None

    def append_exit(fraction: float, raw_price: float, timestamp: datetime, reason: str) -> None:
        if fraction <= 0:
            return
        fill = _fill_price(raw_price, side="sell", slippage_bps=slippage_bps_per_side)
        exit_legs.append(ExitLeg(fraction, timestamp, raw_price, fill, reason))

    for bar in eligible:
        # Always check the stop that was active before this candle. This also
        # handles gaps and gives stops precedence when OHLC touches both levels.
        if bar.open <= active_stop:
            stop_price = bar.open
            stop_reason = "stop_gap"
        elif bar.low <= active_stop:
            stop_price = active_stop
            stop_reason = "stop_loss"
        else:
            stop_price = None
            stop_reason = ""

        if stop_price is not None:
            stop_time = bar.start_time if stop_reason == "stop_gap" else bar.end_time
            if partial_taken:
                runner_reason = "atr_trailing_stop_gap" if stop_reason == "stop_gap" else "atr_trailing_stop"
                append_exit(remaining_fraction, stop_price, stop_time, runner_reason)
                exit_reason = f"partial_1r_then_{runner_reason}"
            elif trail_active and exit_policy == "atr_trailing_1r":
                runner_reason = "atr_trailing_stop_gap" if stop_reason == "stop_gap" else "atr_trailing_stop"
                append_exit(remaining_fraction, stop_price, stop_time, runner_reason)
                exit_reason = runner_reason
            else:
                append_exit(remaining_fraction, stop_price, stop_time, stop_reason)
                exit_reason = stop_reason
            remaining_fraction = 0.0
            break

        if exit_policy == "fixed_1_5r":
            target = effective_candidate.target_price
            if bar.open >= target:
                append_exit(1.0, bar.open, bar.start_time, "target_gap")
                exit_reason = "target_gap"
                remaining_fraction = 0.0
                break
            if bar.high >= target:
                append_exit(1.0, target, bar.end_time, "target")
                exit_reason = "target"
                remaining_fraction = 0.0
                break
        elif one_r_trigger is not None:
            if exit_policy == "partial_1r_atr_trail" and not partial_taken:
                if bar.open >= one_r_trigger:
                    scale_price, scale_time = bar.open, bar.start_time
                elif bar.high >= one_r_trigger:
                    scale_price, scale_time = one_r_trigger, bar.end_time
                else:
                    scale_price, scale_time = None, None
                if scale_price is not None and scale_time is not None:
                    append_exit(partial_exit_fraction, scale_price, scale_time, "partial_1r_target")
                    remaining_fraction = 1.0 - partial_exit_fraction
                    partial_taken = True
                    trail_active = True
            elif exit_policy == "atr_trailing_1r" and not trail_active:
                # +1R is an activation threshold, not an exit target.
                if bar.high >= one_r_trigger:
                    trail_active = True

            # Use this completed candle's high to ratchet the stop, but only
            # apply the new stop to the next candle.
            highest_high = max(highest_high, bar.high)
            if trail_active:
                chandelier_stop = highest_high - trailing_atr_multiple * candidate.atr_value
                active_stop = max(active_stop, break_even_stop, chandelier_stop)

        # Time-based "no progress" exit, evaluated on completed bars only.
        max_high_seen = max(max_high_seen, bar.high)
        if (
            progress_price is not None and not partial_taken and not trail_active
            and bar.end_time >= candidate.entry_time + timedelta(minutes=no_progress_minutes)
            and max_high_seen < progress_price
        ):
            append_exit(remaining_fraction, bar.close, bar.end_time, "no_progress_exit")
            exit_reason = "no_progress_exit"
            remaining_fraction = 0.0
            break

    if remaining_fraction > 0:
        last = eligible[-1]
        local_end = last.end_time.astimezone(INDIA_TZ)
        if candidate.strategy == "intraday":
            session_close = datetime.combine(local_date(last.end_time), time(15, 30), tzinfo=INDIA_TZ)
            if local_end >= session_close:
                base_reason = "session_flatten"
            elif holding_limit_reached or last.end_time >= max_exit_time:
                base_reason = "max_holding_exit"
            else:
                base_reason = "data_end_mark"
        else:
            session_close_cutoff = datetime.combine(
                local_date(last.end_time), time(15, 0), tzinfo=INDIA_TZ
            )
            if (holding_limit_reached or len(sessions) >= int(max_sessions or 20)) and local_end >= session_close_cutoff:
                base_reason = "max_holding_period"
            else:
                base_reason = "data_end_mark"
        append_exit(remaining_fraction, last.close, last.end_time, base_reason)
        if partial_taken:
            exit_reason = f"partial_1r_then_{base_reason}"
        elif trail_active and exit_policy == "atr_trailing_1r":
            exit_reason = f"atr_trailing_{base_reason}"
        else:
            exit_reason = base_reason
        remaining_fraction = 0.0

    if not exit_legs or exit_reason is None:
        return None
    if abs(sum(leg.fraction for leg in exit_legs) - 1.0) > 1e-8:
        raise RuntimeError("exit leg fractions must sum to 1.0")

    weighted_exit_fill = sum(leg.fraction * leg.exit_fill for leg in exit_legs)
    final_exit_time = max(leg.exit_time for leg in exit_legs)
    gross_pnl = weighted_exit_fill - entry_fill
    fees = (entry_fill + weighted_exit_fill) * fee_rate
    net_pnl = gross_pnl - fees
    weighted_benchmark: float | None = None
    if benchmark_candles:
        benchmark_legs = [
            (leg.fraction, _benchmark_return(benchmark_candles, candidate.entry_time, leg.exit_time))
            for leg in exit_legs
        ]
        available = [(fraction, value) for fraction, value in benchmark_legs if value is not None]
        if available and abs(sum(fraction for fraction, _ in available) - 1.0) < 1e-8:
            weighted_benchmark = sum(fraction * value for fraction, value in available)

    if exit_policy == "partial_1r_atr_trail" and partial_taken:
        # Explicitly communicate that the first target was hit before the runner exit.
        pass

    return TradeResult(
        candidate=effective_candidate,
        exit_time=final_exit_time,
        entry_fill=entry_fill,
        exit_fill=weighted_exit_fill,
        gross_pnl_per_share=gross_pnl,
        net_pnl_per_share=net_pnl,
        gross_return_pct=(gross_pnl / entry_fill) * 100.0,
        net_return_pct=(net_pnl / entry_fill) * 100.0,
        exit_reason=exit_reason,
        benchmark_return_pct=weighted_benchmark,
        planned_target_price=planned_target_price,
        expected_net_reward_risk=expected_net_reward_risk,
        execution_level_policy=execution_level_policy,
        exit_policy=exit_policy,
        exit_legs=tuple(exit_legs),
        active_target_price=active_target_price,
        first_scale_price=first_scale_price,
        first_scale_r=(trailing_activation_r if exit_policy == "partial_1r_atr_trail" else None),
        trailing_activation_r=(trailing_activation_r if exit_policy != "fixed_1_5r" else None),
        trailing_atr_multiple=(trailing_atr_multiple if exit_policy != "fixed_1_5r" else None),
        partial_exit_fraction=(partial_exit_fraction if exit_policy == "partial_1r_atr_trail" else None),
        net_risk_per_share=expected_net_risk,
    )

def _filter_signal_window(
    candidates: Sequence[TradeCandidate], start_date: date | None, end_date: date | None
) -> tuple[TradeCandidate, ...]:
    result = []
    for candidate in candidates:
        day = local_date(candidate.signal_time)
        if start_date and day < start_date:
            continue
        if end_date and day > end_date:
            continue
        result.append(candidate)
    return tuple(result)





def stable_tiebreak(trade: TradeResult) -> str:
    """Deterministic pseudo-random tie-break so equal scores never favour A-Z symbols."""
    key = f"{trade.candidate.symbol}|{trade.candidate.entry_time.isoformat()}"
    return hashlib.sha1(key.encode()).hexdigest()


def select_sequential_trades(
    trades: Sequence[TradeResult], *, max_open_positions: int = 1,
    priority: Callable[[TradeResult], tuple] | None = None,
    eligible: Callable[[TradeResult], bool] | None = None,
) -> tuple[TradeResult, ...]:
    """Select trade opportunities as portfolio slots become available.

    Candidates are considered in entry-time order. When several are actionable
    at exactly the same time, the lowest `priority` tuple wins (default: highest
    score, then a stable hash tie-break). `eligible` lets the caller drop
    candidates that could not actually be funded *before* they occupy a slot,
    so an unaffordable signal does not block an affordable later one.
    Candidates arriving while all slots are occupied are discarded, not queued.
    A data-end mark blocks the slot for the rest of the replay.
    """
    if max_open_positions < 1:
        raise ValueError("max_open_positions must be at least 1")
    rank = priority or (lambda trade: (-trade.candidate.score, stable_tiebreak(trade)))
    pool = [t for t in trades if eligible is None or eligible(t)]
    ordered = sorted(pool, key=lambda trade: (trade.candidate.entry_time, rank(trade)))
    active: list[tuple[datetime, str]] = []
    selected: list[TradeResult] = []
    cursor = 0
    while cursor < len(ordered):
        entry_time = ordered[cursor].candidate.entry_time
        end = cursor + 1
        while end < len(ordered) and ordered[end].candidate.entry_time == entry_time:
            end += 1

        # An exit at the same instant is processed before a new entry.
        active = [position for position in active if position[0] > entry_time]
        active_symbols = {symbol for _, symbol in active}
        free_slots = max_open_positions - len(active)
        if free_slots > 0:
            for trade in ordered[cursor:end]:
                symbol = trade.candidate.symbol
                if symbol in active_symbols:
                    continue
                selected.append(trade)
                active_symbols.add(symbol)
                if is_data_end_mark(trade.exit_reason):
                    block_until = datetime.max.replace(tzinfo=entry_time.tzinfo)
                else:
                    block_until = trade.exit_time
                active.append((block_until, symbol))
                free_slots -= 1
                if free_slots == 0:
                    break
        cursor = end

    return tuple(selected)


def min_affordable_quantity_check(
    *, capital: float, risk_per_trade_pct: float, fee_bps_per_side: float = 10.0,
    slippage_bps_per_side: float = 5.0,
) -> Callable[[TradeResult], bool]:
    """Eligibility test mirroring simulate_paper_portfolio's one-share minimum."""
    fee = fee_bps_per_side / 10_000.0

    def check(trade: TradeResult) -> bool:
        c = trade.candidate
        stop_fill = _fill_price(c.stop_price, side="sell", slippage_bps=slippage_bps_per_side)
        unit_risk = trade.entry_fill * (1 + fee) - stop_fill * (1 - fee)
        if unit_risk <= 0:
            return False
        budget = capital * risk_per_trade_pct / 100.0 * c.risk_multiplier
        return budget >= unit_risk and capital >= trade.entry_fill * (1 + fee)

    return check


def run_strategy_backtests(
    *,
    mode: str,
    daily_by_symbol: Mapping[str, Sequence[Candle]],
    hourly_by_symbol: Mapping[str, Sequence[Candle]],
    five_minute_by_symbol: Mapping[str, Sequence[Candle]],
    one_minute_by_symbol: Mapping[str, Sequence[Candle]],
    nifty50_daily: Sequence[Candle],
    nifty200_daily: Sequence[Candle],
    nifty200_five_minute: Sequence[Candle] = (),
    nifty200_hourly: Sequence[Candle] = (),
    start_date: date | None = None,
    end_date: date | None = None,
    top_n: int = 5,
    minimum_score: float = 70.0,
    fee_bps_per_side: float = 10.0,
    slippage_bps_per_side: float = 5.0,
    selection_mode: str = "sequential",
    max_open_positions: int = 1,
    execution_level_policy: str = "cost-aware",
    intraday_entry_cutoff_time: time | None = None,
    intraday_relative_volume_min: float = 1.5,
    intraday_setup: str = "breakout",
    exit_policy: str = "fixed_1_5r",
    partial_exit_fraction: float = 0.5,
    trailing_atr_multiple: float = 2.0,
    trailing_activation_r: float = 1.0,
    pullback_params: PullbackParams | None = None,
    feature_cache: dict | None = None,
    no_progress_minutes: int | None = None,
    no_progress_r: float = 0.5,
    r_multiple_override: float | None = None,
    eligibility: Callable[[TradeResult], bool] | None = None,
    candidate_filter: Callable[[TradeCandidate], bool] | None = None,
    swing_params: SwingParams | None = None,
    swing_feature_cache: dict | None = None,
    max_holding_sessions: int = 20,
) -> dict[str, Any]:
    """Run independent strategies and select signals sequentially by portfolio availability.

    In sequential mode, a new position is considered only after a previous
    selected trade exits. If multiple candidates share the same entry timestamp,
    the highest score is selected. The legacy top-n policy remains available
    for comparison, but is no longer the default.
    """
    if mode not in {"intraday", "swing", "both"}:
        raise ValueError("mode must be intraday, swing or both")
    if selection_mode not in {"sequential", "top-n"}:
        raise ValueError("selection_mode must be sequential or top-n")
    if max_open_positions < 1:
        raise ValueError("max_open_positions must be at least 1")
    if execution_level_policy not in {"cost-aware", "legacy"}:
        raise ValueError("execution_level_policy must be 'cost-aware' or 'legacy'")
    if intraday_relative_volume_min <= 0:
        raise ValueError("intraday_relative_volume_min must be positive")
    if intraday_setup not in {"breakout", "pullback"}:
        raise ValueError("intraday_setup must be breakout or pullback")
    if exit_policy not in {"fixed_1_5r", "partial_1r_atr_trail", "atr_trailing_1r"}:
        raise ValueError("unsupported exit_policy")
    if not 0 < partial_exit_fraction < 1 or trailing_atr_multiple <= 0 or trailing_activation_r <= 0:
        raise ValueError("invalid adaptive exit configuration")

    output: dict[str, Any] = {
        "qualified_candidates": {}, "selected_candidates": {},
        "qualified_trades": {}, "trades": {}, "qualified_metrics": {},
        "selection_comparison": {}, "metrics": {},
    }

    def process_strategy(
        strategy: str, candidates: Sequence[TradeCandidate],
        execution_by_symbol: Mapping[str, Sequence[Candle]],
        benchmark: Sequence[Candle],
    ) -> None:
        in_window = _filter_signal_window(candidates, start_date, end_date)
        qualified_results: list[TradeResult] = []
        if candidate_filter is not None:
            in_window = [c for c in in_window if candidate_filter(c)]
        for candidate in in_window:
            if r_multiple_override is not None:
                risk = candidate.reference_price - candidate.stop_price
                candidate = replace(
                    candidate, risk_reward=r_multiple_override,
                    target_price=candidate.reference_price + risk * r_multiple_override,
                )
            result = simulate_candidate(
                candidate, execution_by_symbol.get(candidate.symbol, ()),
                benchmark_candles=benchmark,
                fee_bps_per_side=fee_bps_per_side,
                slippage_bps_per_side=slippage_bps_per_side,
                execution_level_policy=execution_level_policy,
                exit_policy=exit_policy,
                partial_exit_fraction=partial_exit_fraction,
                trailing_atr_multiple=trailing_atr_multiple,
                trailing_activation_r=trailing_activation_r,
                no_progress_minutes=no_progress_minutes, no_progress_r=no_progress_r,
                max_holding_sessions=max_holding_sessions,
            )
            if result:
                qualified_results.append(result)

        if selection_mode == "sequential":
            selected_results = list(
                select_sequential_trades(
                    qualified_results, max_open_positions=max_open_positions, eligible=eligibility,
                )
            )
            comparison = compare_sequential_selection(selected_results, qualified_results)
        else:
            top_candidates = select_top_n(in_window, top_n=top_n, minimum_score=minimum_score)
            selected_keys = {
                (item.strategy, item.symbol, item.signal_time, item.entry_time)
                for item in top_candidates
            }
            selected_results = [
                trade for trade in qualified_results
                if (trade.candidate.strategy, trade.candidate.symbol,
                    trade.candidate.signal_time, trade.candidate.entry_time) in selected_keys
            ]
            comparison = compare_top_selection(selected_results, qualified_results)

        output["qualified_candidates"][strategy] = in_window
        output["selected_candidates"][strategy] = tuple(t.candidate for t in selected_results)
        output["qualified_trades"][strategy] = tuple(qualified_results)
        output["trades"][strategy] = tuple(selected_results)
        output["qualified_metrics"][strategy] = calculate_metrics(qualified_results)
        output["selection_comparison"][strategy] = comparison
        output["metrics"][strategy] = calculate_metrics(selected_results)

    if mode in {"intraday", "both"}:
        generator = (
            generate_intraday_pullback_candidates
            if intraday_setup == "pullback" else generate_intraday_candidates
        )
        raw_intraday = generator(
            five_minute_by_symbol, one_minute_by_symbol,
            nifty50_daily, nifty200_daily, minimum_score=minimum_score,
            relative_volume_min=intraday_relative_volume_min,
            entry_cutoff_time=intraday_entry_cutoff_time,
            **({"params": pullback_params, "feature_cache": feature_cache}
               if intraday_setup == "pullback" else {}),
        )
        process_strategy(
            "intraday", raw_intraday, one_minute_by_symbol, nifty200_five_minute
        )

    if mode in {"swing", "both"}:
        raw_swing = generate_swing_candidates(
            daily_by_symbol, hourly_by_symbol,
            nifty50_daily, nifty200_daily, minimum_score=minimum_score,
            **({"params": swing_params, "feature_cache": swing_feature_cache}
               if swing_params is not None else {}),
        )
        process_strategy(
            "swing", raw_swing, hourly_by_symbol, nifty200_hourly or nifty200_daily
        )

    # In combined mode, both strategies share the same portfolio slots. Re-run
    # selection over their union so intraday and swing cannot double-allocate.
    if mode == "both" and selection_mode == "sequential":
        combined_qualified = tuple(
            trade for strategy in ("intraday", "swing")
            for trade in output["qualified_trades"].get(strategy, ())
        )
        combined_selected = select_sequential_trades(
            combined_qualified, max_open_positions=max_open_positions
        )
        for strategy in ("intraday", "swing"):
            strategy_selected = tuple(
                trade for trade in combined_selected if trade.candidate.strategy == strategy
            )
            strategy_qualified = output["qualified_trades"].get(strategy, ())
            output["trades"][strategy] = strategy_selected
            output["selected_candidates"][strategy] = tuple(
                trade.candidate for trade in strategy_selected
            )
            output["metrics"][strategy] = calculate_metrics(strategy_selected)
            output["selection_comparison"][strategy] = compare_sequential_selection(
                strategy_selected, strategy_qualified
            )

    if mode == "both":
        combined = tuple(output["trades"].get("intraday", ())) + tuple(output["trades"].get("swing", ()))
        output["metrics"]["combined"] = calculate_metrics(
            tuple(sorted(combined, key=lambda item: item.candidate.entry_time))
        )
    output["selection_policy"] = selection_mode
    output["max_open_positions"] = max_open_positions
    output["execution_level_policy"] = execution_level_policy
    output["intraday_entry_cutoff_time"] = (
        intraday_entry_cutoff_time.isoformat() if intraday_entry_cutoff_time else None
    )
    output["intraday_relative_volume_min"] = intraday_relative_volume_min
    output["intraday_setup"] = intraday_setup
    output["exit_policy"] = exit_policy
    output["partial_exit_fraction"] = partial_exit_fraction
    output["trailing_atr_multiple"] = trailing_atr_multiple
    output["trailing_activation_r"] = trailing_activation_r
    return output


def _whole_share_exit_fill(trade: TradeResult, quantity: int) -> float:
    """Compute the blended exit fill after allocating partial legs to whole shares.

    Each non-final tranche receives floor(total_quantity * fraction) shares;
    rounding remainder stays in the final runner tranche. Thus a one-share
    position cannot be partially sold and follows the final exit leg.
    """
    if quantity < 1:
        raise ValueError("quantity must be at least one")
    legs = trade.exit_legs
    if not legs:
        return trade.exit_fill
    remaining = quantity
    allocated: list[tuple[int, float]] = []
    for leg in legs[:-1]:
        leg_quantity = min(remaining, floor(quantity * leg.fraction))
        allocated.append((leg_quantity, leg.exit_fill))
        remaining -= leg_quantity
    allocated.append((remaining, legs[-1].exit_fill))
    return sum(count * price for count, price in allocated) / quantity


def simulate_paper_portfolio(
    trades: Sequence[TradeResult], *, starting_capital: float = 1000.0,
    risk_per_trade_pct: float = 0.5, max_open_positions: int = 1,
    fee_bps_per_side: float = 10.0, slippage_bps_per_side: float = 5.0,
) -> dict[str, Any]:
    """Apply whole-share position sizing and a simple cash/overlap constraint."""
    if (
        starting_capital <= 0
        or not 0 < risk_per_trade_pct <= 100
        or max_open_positions < 1
        or fee_bps_per_side < 0
        or slippage_bps_per_side < 0
        or fee_bps_per_side >= 10_000
        or slippage_bps_per_side >= 10_000
    ):
        raise ValueError("invalid portfolio configuration")
    fee_rate = fee_bps_per_side / 10_000.0
    cash = float(starting_capital)
    active: list[dict[str, Any]] = []
    fills: list[PortfolioFill] = []
    used_symbols: set[str] = set()

    def realize_until(timestamp: datetime) -> None:
        nonlocal cash, active, used_symbols
        remaining = []
        for position in active:
            trade: TradeResult = position["trade"]
            if trade.exit_time <= timestamp:
                portfolio_exit_fill = _whole_share_exit_fill(trade, position["qty"])
                proceeds = position["qty"] * portfolio_exit_fill * (1.0 - fee_rate)
                cash += proceeds
                net_pnl = proceeds - position["cash_outlay"]
                fills.append(PortfolioFill(
                    symbol=trade.candidate.symbol, strategy=trade.candidate.strategy,
                    entry_time=trade.candidate.entry_time, exit_time=trade.exit_time,
                    quantity=position["qty"], entry_price=trade.entry_fill,
                    exit_price=portfolio_exit_fill, net_pnl=net_pnl,
                    ending_cash=cash,
                    status=("marked_to_market_at_data_end" if is_data_end_mark(trade.exit_reason) else "closed"),
                    exit_policy=trade.exit_policy,
                ))
                used_symbols.discard(trade.candidate.symbol)
            else:
                remaining.append(position)
        active = remaining

    accepted = 0
    rejected: dict[str, int] = defaultdict(int)
    for trade in sorted(trades, key=lambda item: item.candidate.entry_time):
        realize_until(trade.candidate.entry_time)
        candidate = trade.candidate
        if len(active) >= max_open_positions:
            rejected["max_open_positions"] += 1
            continue
        if candidate.symbol in used_symbols:
            rejected["duplicate_open_symbol"] += 1
            continue
        marked_equity = cash + sum(
            position["qty"] * position["trade"].entry_fill for position in active
        )
        risk_budget = marked_equity * risk_per_trade_pct / 100.0 * candidate.risk_multiplier
        expected_stop_fill = _fill_price(
            candidate.stop_price, side="sell", slippage_bps=slippage_bps_per_side
        )
        expected_stop_proceeds_after_fee = expected_stop_fill * (1.0 - fee_rate)
        entry_cost_after_fee = trade.entry_fill * (1.0 + fee_rate)
        unit_risk = max(entry_cost_after_fee - expected_stop_proceeds_after_fee, 0.0)
        if unit_risk <= 0:
            rejected["invalid_stop"] += 1
            continue
        quantity_risk = floor(risk_budget / unit_risk)
        quantity_cash = floor(cash / (trade.entry_fill * (1.0 + fee_rate)))
        quantity = min(quantity_risk, quantity_cash)
        if quantity < 1:
            rejected["insufficient_capital_or_risk_budget"] += 1
            continue
        outlay = quantity * trade.entry_fill * (1.0 + fee_rate)
        cash -= outlay
        active.append({"trade": trade, "qty": quantity, "cash_outlay": outlay})
        used_symbols.add(candidate.symbol)
        accepted += 1
    for position in sorted(active, key=lambda item: item["trade"].exit_time):
        trade = position["trade"]
        portfolio_exit_fill = _whole_share_exit_fill(trade, position["qty"])
        proceeds = position["qty"] * portfolio_exit_fill * (1.0 - fee_rate)
        cash += proceeds
        net_pnl = proceeds - position["cash_outlay"]
        fills.append(PortfolioFill(
            symbol=trade.candidate.symbol, strategy=trade.candidate.strategy,
            entry_time=trade.candidate.entry_time, exit_time=trade.exit_time,
            quantity=position["qty"], entry_price=trade.entry_fill,
            exit_price=portfolio_exit_fill, net_pnl=net_pnl,
            ending_cash=cash,
            status=("marked_to_market_at_data_end" if is_data_end_mark(trade.exit_reason) else "closed_at_backtest_end"),
            exit_policy=trade.exit_policy,
        ))

    # Realized-cash drawdown; open positions are not marked to market here.
    realized_equity = peak_equity = float(starting_capital)
    realized_drawdown = 0.0
    for fill in sorted(fills, key=lambda item: item.exit_time):
        realized_equity += fill.net_pnl
        peak_equity = max(peak_equity, realized_equity)
        if peak_equity > 0:
            realized_drawdown = max(
                realized_drawdown,
                (peak_equity - realized_equity) / peak_equity * 100.0,
            )
    return {
        "starting_capital": starting_capital,
        "ending_cash": cash,
        "net_pnl": cash - starting_capital,
        "return_pct": (cash / starting_capital - 1.0) * 100.0,
        "realized_equity_max_drawdown_pct": realized_drawdown,
        "accepted_positions": accepted,
        "fills": tuple(fills),
        "rejections": dict(rejected),
    }
