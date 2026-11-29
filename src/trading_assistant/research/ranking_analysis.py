"""Why does a selected set beat the pool while the score has ~0 correlation with returns?

Candidate explanations this module can test with your own data:
  1. Score has almost no resolution (most qualified signals land on a handful of
     values) so ranking is dominated by ties.
  2. "Lift" comes from *when* trades are taken (time of day / market day), not from
     the score: sequential selection takes the first actionable signal, the pool
     is dominated by clustered signals on a few busy days.
  3. The score rewards things (e.g. ever-higher relative volume) that the data does
     not reward monotonically.
  4. n is simply too small: lift is within sampling noise.
"""
from __future__ import annotations

import random
from collections import Counter, defaultdict
from collections.abc import Callable, Sequence
from statistics import mean, pstdev

from trading_assistant.backtesting.engine import select_sequential_trades, stable_tiebreak
from trading_assistant.backtesting.metrics import spearman_correlation
from trading_assistant.backtesting.models import TradeResult
from trading_assistant.backtesting.stats import completed
from trading_assistant.market.timezones import INDIA_TZ
from trading_assistant.strategies.common import local_date


def score_resolution(pool: Sequence[TradeResult]) -> dict:
    rows = completed(pool)
    scores = [round(t.candidate.score, 6) for t in rows]
    if not scores:
        return {"trades": 0}
    counts = Counter(scores)
    by_time: dict[object, list[float]] = defaultdict(list)
    for t in rows:
        by_time[t.candidate.entry_time].append(t.candidate.score)
    tied_top = [sum(s == max(v) for s in v) > 1 for v in by_time.values() if len(v) > 1]
    return {
        "trades": len(rows), "distinct_scores": len(counts), "min_score": min(scores),
        "max_score": max(scores), "most_common_share": counts.most_common(1)[0][1] / len(scores),
        "simultaneous_groups": len(tied_top),
        "share_of_groups_with_tied_top_score": (sum(tied_top) / len(tied_top)) if tied_top else None,
        "interpretation": "if distinct_scores is small / ties are common, 'best score' is mostly a coin flip",
    }


def feature_vs_r(pool: Sequence[TradeResult]) -> list[dict]:
    """Spearman of each recorded entry feature (and the score) vs net R, raw and day-demeaned."""
    rows = completed(pool)
    day_mean: dict[object, list[float]] = defaultdict(list)
    for t in rows:
        day_mean[local_date(t.candidate.entry_time)].append(t.net_r)
    day_avg = {d: mean(v) for d, v in day_mean.items()}
    names = sorted({k for t in rows for k in t.candidate.features} | {"score"})
    out = []
    for name in names:
        xs, ys, ys_dm = [], [], []
        for t in rows:
            x = t.candidate.score if name == "score" else t.candidate.features.get(name)
            if x is None or x != x:
                continue
            xs.append(float(x)); ys.append(t.net_r)
            ys_dm.append(t.net_r - day_avg[local_date(t.candidate.entry_time)])
        out.append({"feature": name, "n": len(xs),
                    "spearman_vs_r": spearman_correlation(xs, ys),
                    "spearman_vs_r_within_day": spearman_correlation(xs, ys_dm),
                    "approx_noise_band_2se": 2.0 / (len(xs) ** 0.5) if xs else None})
    return out


def bucket_table(pool: Sequence[TradeResult], feature: str, edges: Sequence[float]) -> list[dict]:
    rows = completed(pool)
    groups: dict[int, list[float]] = defaultdict(list)
    for t in rows:
        x = t.candidate.score if feature == "score" else t.candidate.features.get(feature)
        if x is None or x != x:
            continue
        groups[sum(x >= e for e in edges)].append(t.net_r)
    labels = [f"<{edges[0]}"] + [f"{a}-{b}" for a, b in zip(edges, edges[1:])] + [f">={edges[-1]}"]
    return [{"feature": feature, "bucket": labels[i], "n": len(v), "mean_r": mean(v),
             "win_rate": sum(r > 0 for r in v) / len(v)} for i, v in sorted(groups.items())]


def _policy_mean_r(pool, priority, max_open) -> tuple[float | None, int]:
    sel = [t for t in select_sequential_trades(pool, max_open_positions=max_open, priority=priority)
           if t.net_r is not None]
    return (mean(t.net_r for t in sel) if sel else None), len(sel)


def selection_policy_comparison(
    pool: Sequence[TradeResult], *, max_open: int = 1, random_draws: int = 300, seed: int = 11,
) -> dict:
    """Mean R of sequential selection under different priority rules, incl. a random baseline.

    If 'score' is not clearly above 'random', the score is not adding value; any 'lift'
    over the pool comes from timing/clustering.
    """
    rows = completed(pool)
    def feat(name, sign):
        return lambda t: (sign * (t.candidate.features.get(name) or 0.0), stable_tiebreak(t))
    policies: dict[str, Callable] = {
        "score_desc": lambda t: (-t.candidate.score, stable_tiebreak(t)),
        "first_come_hash_tiebreak": lambda t: (0, stable_tiebreak(t)),
    }
    names = sorted({k for t in rows for k in t.candidate.features})
    for name in names:
        policies[f"{name}_desc"] = feat(name, -1)
        policies[f"{name}_asc"] = feat(name, 1)
    results = {}
    for label, pr in policies.items():
        m, n = _policy_mean_r(rows, pr, max_open)
        results[label] = {"mean_r": m, "trades": n}
    rng = random.Random(seed)
    draws = []
    for _ in range(random_draws):
        salt = rng.random()
        draws.append(_policy_mean_r(rows, lambda t, s=salt: (random.Random(f"{s}|{stable_tiebreak(t)}").random(),), max_open)[0])
    draws = [d for d in draws if d is not None]
    results["random_baseline"] = {
        "mean_r": mean(draws) if draws else None,
        "stdev_across_draws": pstdev(draws) if len(draws) > 1 else None, "draws": len(draws)}
    results["pool_mean_r"] = {"mean_r": mean(t.net_r for t in rows) if rows else None, "trades": len(rows)}
    return results


def lift_decomposition(selected: Sequence[TradeResult], pool: Sequence[TradeResult]) -> dict:
    """Split (selected mean - pool mean) into a timing part and a within-slot part."""
    sel, rows = completed(selected), completed(pool)
    if not sel or not rows:
        return {}
    def slot(t):
        local = t.candidate.entry_time.astimezone(INDIA_TZ)
        return (local.hour, local.minute // 30)
    slot_mean = {}
    grouped = defaultdict(list)
    for t in rows:
        grouped[slot(t)].append(t.net_r)
    for k, v in grouped.items():
        slot_mean[k] = mean(v)
    pool_mean = mean(t.net_r for t in rows)
    sel_mean = mean(t.net_r for t in sel)
    timing = mean(slot_mean.get(slot(t), pool_mean) for t in sel) - pool_mean
    return {"pool_mean_r": pool_mean, "selected_mean_r": sel_mean, "total_lift_r": sel_mean - pool_mean,
            "timing_component_r": timing, "within_slot_component_r": sel_mean - pool_mean - timing,
            "selected_n": len(sel), "note": "timing = which half-hour slots the selected trades fall in"}
