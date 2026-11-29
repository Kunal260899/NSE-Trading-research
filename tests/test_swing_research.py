from datetime import date

from trading_assistant.research.swing_runner import (
    baseline_and_sensitivity, period_reports, run_swing_walk_forward, simulate_swing,
)
from trading_assistant.research.synthetic import make_market
from trading_assistant.research.walk_forward import make_calendar_folds
from trading_assistant.strategies.swing import SwingParams, generate_swing_candidates

LOOSE = SwingParams(min_score=50.0, rel_volume_min=1.0)


def _market(seed=9, sessions=60):
    return make_market([f"S{i:02d}" for i in range(25)], sessions=sessions, seed=seed,
                       trend_persistence=0.0, history_days=260)


def test_default_params_reproduce_the_legacy_generator_exactly():
    m = _market(sessions=30)
    args = (m["daily"], m["hourly"], m["nifty50"], m["nifty200"])
    legacy = generate_swing_candidates(*args, minimum_score=50.0, relative_volume_min=1.0)
    new = generate_swing_candidates(*args, params=LOOSE)
    assert legacy == new and len(new) > 0


def test_param_validation_and_stop_width_floor():
    for bad in ({"stop_mode": "x"}, {"rsi_min": 70, "rsi_max": 60}, {"min_stop_pct": 5, "max_stop_pct": 4}):
        try:
            SwingParams(**bad)
        except ValueError:
            continue
        raise AssertionError(bad)
    m = _market(sessions=30)
    args = (m["daily"], m["hourly"], m["nifty50"], m["nifty200"])
    floor = generate_swing_candidates(*args, params=SwingParams(min_score=50.0, rel_volume_min=1.0, min_stop_pct=6.0))
    assert floor and all(c.features["stop_pct"] >= 6.0 - 1e-9 for c in floor)


def test_sensitivity_and_period_reports_run():
    m = _market(sessions=40)
    rows = baseline_and_sensitivity(m, LOOSE, axes={"target_r": [3.0], "stop_mode": ["wider"]},
                                    start=m["session_days"][0], end=m["session_days"][-1])
    assert rows[0]["variant"] == "BASELINE" and len(rows) == 3
    rep = simulate_swing(m, LOOSE, {}, start=m["session_days"][0], end=m["session_days"][-1])
    tables = period_reports(rep["trades"]["swing"])
    assert set(tables) == {"by_year", "by_quarter", "by_regime", "by_exit_reason", "by_stop_width"}


def test_calendar_folds_are_chronological_and_never_overlap():
    folds = make_calendar_folds(date(2022, 2, 1), date(2026, 11, 23), train_months=24, test_months=6)
    assert len(folds) >= 4
    for a, b in zip(folds, folds[1:]):
        assert a.test[1] < b.test[0]
    assert all(f.train[1] < f.test[0] for f in folds)
    assert folds[-1].test[1] <= date(2026, 11, 30)


def test_swing_walk_forward_runs_end_to_end_on_synthetic_data():
    m = _market(sessions=90)
    first, last = m["session_days"][0], m["session_days"][-1]
    out = run_swing_walk_forward(m, LOOSE, first=first, last=last, train_months=2, test_months=1,
                                 axes={"target_r": [2.0, 3.0], "stop_mode": ["tighter", "wider"]},
                                 min_train_trades=3, start=first, end=last)
    assert len(out["folds"]) >= 1 and out["grid_size"] == 4
    assert "oos_by_year" in out
