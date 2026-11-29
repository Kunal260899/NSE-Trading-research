from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable

from trading_assistant.strategies.models import TradeCandidate


def select_top_n(
    candidates: Iterable[TradeCandidate], *, top_n: int = 5,
    minimum_score: float = 70.0,
) -> tuple[TradeCandidate, ...]:
    """Select up to top_n candidates at each actual confirmation/decision time.

    Grouping on confirmation_time prevents a later confirmation from influencing
    the ranking of a candidate that would have been actionable earlier.
    """
    if top_n < 1:
        raise ValueError("top_n must be at least 1")
    grouped: dict[tuple[str, object], list[TradeCandidate]] = defaultdict(list)
    for candidate in candidates:
        if candidate.score >= minimum_score:
            grouped[(candidate.strategy, candidate.confirmation_time)].append(candidate)
    selected: list[TradeCandidate] = []
    for key in sorted(grouped, key=lambda item: (item[0], item[1])):
        seen: set[str] = set()
        ranked = sorted(
            grouped[key], key=lambda item: (-item.score, item.symbol)
        )
        for candidate in ranked:
            if candidate.symbol in seen:
                continue
            selected.append(candidate)
            seen.add(candidate.symbol)
            if len(seen) >= top_n:
                break
    return tuple(selected)
