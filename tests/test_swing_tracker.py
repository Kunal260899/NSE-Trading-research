from datetime import date

import pytest

from trading_assistant.live.swing_tracker import run_tracker
from trading_assistant.research.portfolio_analysis import analyze, concentration, max_drawdown_pct
from trading_assistant.research.synthetic import make_market
from trading_assistant.strategies.swing import SwingParams

PARAMS = SwingParams(min_score=50.0, rel_volume_min=1.0)


def _market():
    m = make_market([f"S{i:02d}" for i in range(25)], sessions=70, seed=9, trend_persistence=0.0)
    return {"daily": m["daily"], "hourly": m["hourly"], "nifty50": m["nifty50"], "nifty200": m["nifty200"],
            "days": m["session_days"], "raw": m}


def test_tracker_is_deterministic_freezes_start_and_params_and_records_first_seen(tmp_path):
    m = _market()
    db = tmp_path / "t.sqlite"
    first = run_tracker(m, db_path=db, start_date=m["days"][0], capital=1e6, params=PARAMS)
    assert first.summary["closed_trades"] + len(first.open_positions) > 0
    assert first.new_signals
    again = run_tracker(m, db_path=db, start_date=m["days"][0], capital=1e6, params=PARAMS)
    assert again.new_signals == []                          # nothing is "new" twice
    assert again.summary["realised_pnl"] == first.summary["realised_pnl"]
    with pytest.raises(ValueError):
        run_tracker(m, db_path=db, start_date=m["days"][5], capital=1e6, params=PARAMS)
    with pytest.raises(ValueError):
        run_tracker(m, db_path=db, start_date=m["days"][0], capital=1e6, params=SwingParams(target_r=3.0, min_score=50.0))


def test_portfolio_analysis_helpers():
    assert max_drawdown_pct([100, 120, 90, 130]) == pytest_approx(-25.0)
    trades = [{"symbol": s, "exit_reason": "target", "net_return_pct": r} for s, r in
              [("A", 20.0), ("B", 5.0), ("C", -3.0), ("D", -3.0), ("E", -3.0), ("F", -3.0)]]
    c = concentration(trades, top_ns=(1,))
    assert c["leave_out_top_symbols"][0]["symbols"] == ["A"]
    assert c["leave_out_top_symbols"][0]["mean_return_pct"] < 0 < c["mean_return_pct"]


def pytest_approx(v):
    return pytest.approx(v)
