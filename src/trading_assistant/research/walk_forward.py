"""Walk-forward parameter selection with strictly later, unseen test windows.

Candidate generation is causal (features use only completed past bars), so a
parameter set can be generated once over the full period and its trades sliced
by signal date into train/test windows without leaking future information into
the signals. Parameters are *chosen* using only the train slice and *scored*
only on the following test slice. Chosen parameters are never revisited.
"""
from __future__ import annotations

import itertools
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import date, timedelta

from trading_assistant.backtesting.engine import select_sequential_trades
from trading_assistant.backtesting.models import TradeResult
from trading_assistant.backtesting.stats import r_summary, robust_score
from trading_assistant.strategies.common import local_date


def param_grid(base, axes: Mapping[str, Sequence]) -> list:
    """Cartesian product of `axes` applied to a frozen dataclass `base`."""
    names = list(axes)
    return [replace(base, **dict(zip(names, values)))
            for values in itertools.product(*(axes[n] for n in names))]


@dataclass(frozen=True)
class Fold:
    train: tuple[date, date]
    test: tuple[date, date]


def make_folds(sessions: Sequence[date], *, train_sessions: int, test_sessions: int,
               step_sessions: int | None = None) -> list[Fold]:
    """Rolling windows over sorted session dates; test windows never overlap each other."""
    ordered = sorted(set(sessions))
    step = step_sessions or test_sessions
    folds, start = [], 0
    while start + train_sessions + test_sessions <= len(ordered):
        tr = ordered[start:start + train_sessions]
        te = ordered[start + train_sessions:start + train_sessions + test_sessions]
        folds.append(Fold((tr[0], tr[-1]), (te[0], te[-1])))
        start += step
    return folds


def _add_months(day: date, months: int) -> date:
    index = day.year * 12 + (day.month - 1) + months
    return date(index // 12, index % 12 + 1, 1)


def make_calendar_folds(first: date, last: date, *, train_months: int, test_months: int,
                        step_months: int | None = None) -> list[Fold]:
    """Rolling calendar-month folds (for strategies with few trades, e.g. swing)."""
    step = step_months or test_months
    folds, start = [], date(first.year, first.month, 1)
    while True:
        train_end = _add_months(start, train_months)
        test_end = _add_months(train_end, test_months)
        if test_end > _add_months(date(last.year, last.month, 1), 1):
            break
        folds.append(Fold((start, train_end - timedelta(days=1)), (train_end, test_end - timedelta(days=1))))
        start = _add_months(start, step)
    return folds


def _slice(trades: Sequence[TradeResult], window: tuple[date, date],
           max_open_positions: int, eligible=None) -> tuple[TradeResult, ...]:
    inside = [t for t in trades if window[0] <= local_date(t.candidate.signal_time) <= window[1]]
    return select_sequential_trades(inside, max_open_positions=max_open_positions, eligible=eligible)


@dataclass
class FoldResult:
    fold: Fold
    chosen_index: int
    chosen_params: object
    train_score: float
    train_mean_r: float | None
    test_trades: int
    test_mean_r: float | None
    test_total_r: float
    chosen_test_rank_pct: float | None = None  # 0=best of all param sets on test, 1=worst
    all_test_mean_r: list[float | None] = field(default_factory=list)


def walk_forward(
    results_by_params: Sequence[tuple[object, Sequence[TradeResult]]],
    folds: Sequence[Fold], *, min_train_trades: int = 30, max_open_positions: int = 1,
    z: float = 1.0, eligible=None,
) -> dict:
    """results_by_params: [(params, full-period simulated trades)], one entry per grid point."""
    fold_results: list[FoldResult] = []
    oos_trades: list[TradeResult] = []
    for fold in folds:
        trains = [_slice(tr, fold.train, max_open_positions, eligible) for _, tr in results_by_params]
        scores = [robust_score(t, min_trades=min_train_trades, z=z) for t in trains]
        best = max(range(len(scores)), key=lambda i: scores[i])
        tests = [_slice(tr, fold.test, max_open_positions, eligible) for _, tr in results_by_params]
        test_means = [r_summary(t)["mean_r"] for t in tests]
        if scores[best] == float("-inf"):
            fold_results.append(FoldResult(fold, -1, None, float("-inf"), None, 0, None, 0.0,
                                           None, test_means))
            continue  # no parameter set had enough evidence: stand aside, do not trade
        chosen = tests[best]
        s_train, s_test = r_summary(trains[best]), r_summary(chosen)
        valid = sorted(m for m in test_means if m is not None)
        rank = None
        if s_test["mean_r"] is not None and valid:
            rank = sum(m < s_test["mean_r"] for m in valid) / max(1, len(valid))
            rank = 1.0 - rank
        fold_results.append(FoldResult(
            fold, best, results_by_params[best][0], scores[best], s_train["mean_r"],
            s_test["trades"], s_test["mean_r"], s_test["total_r"], rank, test_means))
        oos_trades.extend(chosen)
    return {"folds": fold_results, "oos_trades": oos_trades, "oos_summary": r_summary(oos_trades),
            "grid_size": len(results_by_params)}
