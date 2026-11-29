from datetime import date

from trading_assistant.research.membership import PointInTimeUniverse
from trading_assistant.research.runner import simulate_params
from trading_assistant.research.synthetic import make_market
from trading_assistant.strategies.intraday_pullback import PullbackParams


def test_membership_spans_and_csv(tmp_path):
    path = tmp_path / "m.csv"
    path.write_text("symbol,from_date,to_date\nabc,2020-01-01,2026-03-04\nxyz,2026-03-10,\n")
    u = PointInTimeUniverse.from_csv(path)
    assert u.is_member("ABC", date(2026, 3, 4)) and not u.is_member("ABC", date(2026, 3, 5))
    assert not u.is_member("XYZ", date(2026, 3, 9)) and u.is_member("XYZ", date(2030, 1, 1))


def test_candidate_filter_drops_signals_outside_membership(tmp_path):
    market = make_market([f"S{i:02d}" for i in range(10)], sessions=12, seed=4)
    params = PullbackParams(rel_volume_min=1.2, min_score=60.0)
    everyone = simulate_params(market, params, {})["qualified_candidates"]["intraday"]
    assert everyone
    keep = everyone[0].symbol
    path = tmp_path / "m.csv"
    path.write_text(f"symbol,from_date,to_date\n{keep},2020-01-01,\n")
    only = simulate_params(market, params, {},
                           candidate_filter=PointInTimeUniverse.from_csv(path).candidate_filter()
                           )["qualified_candidates"]["intraday"]
    assert only and {c.symbol for c in only} == {keep}
