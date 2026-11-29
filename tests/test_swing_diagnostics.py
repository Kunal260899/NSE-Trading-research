from datetime import date

from trading_assistant.research.synthetic import make_market
from trading_assistant.strategies.swing import generate_swing_candidates
from trading_assistant.strategies.swing_diagnostics import STAGES, swing_funnel


def test_funnel_final_stage_matches_real_generator_and_is_monotonic():
    market = make_market([f"S{i:02d}" for i in range(15)], sessions=25, seed=9)
    args = (market["daily"], market["hourly"], market["nifty50"], market["nifty200"])
    start, end = market["session_days"][0], market["session_days"][-1]
    funnel = swing_funnel(*args, start_date=start, end_date=end, minimum_score=50.0)
    counts = [row["survivors"] for row in funnel["funnel"]]
    assert [row["stage"] for row in funnel["funnel"]] == list(STAGES)
    assert counts[3:] == sorted(counts[3:], reverse=True)   # a funnel never grows
    real = [c for c in generate_swing_candidates(*args, minimum_score=50.0)
            if start <= c.signal_time.date() <= end]
    assert counts[-1] == len(real)


def test_funnel_rows_list_symbols_and_watchlist_adds_latest_day():
    market = make_market([f"S{i:02d}" for i in range(15)], sessions=25, seed=9)
    args = (market["daily"], market["hourly"], market["nifty50"], market["nifty200"])
    start, end = market["session_days"][0], market["session_days"][-1]
    base = swing_funnel(*args, start_date=start, end_date=end, minimum_score=50.0)
    counts = {r["stage"]: r["survivors"] for r in base["funnel"]}
    assert len(base["rows"]) == counts["relative_volume_ok"]
    picks = [r for r in base["rows"] if r["stage_reached"].startswith("PICK")]
    assert len(picks) == counts["valid_stop_and_target"]
    assert all({"entry_est", "stop", "target", "symbol"} <= set(p) for p in picks)
    watch = swing_funnel(*args, start_date=start, end_date=end, minimum_score=50.0, include_latest=True)
    assert {r["stage"]: r["survivors"] for r in watch["funnel"]}["rows_evaluated"] > counts["rows_evaluated"]
