from datetime import date, datetime, timedelta, timezone

from trading_assistant.backtesting.models import TradeResult
from trading_assistant.research.walk_forward import make_folds, param_grid, walk_forward
from trading_assistant.strategies.intraday_pullback import PullbackParams
from trading_assistant.strategies.models import TradeCandidate


def _trade(day_index, r, minute=0, symbol="ABC"):
    t0 = datetime(2026, 3, 2, 4, 0, tzinfo=timezone.utc) + timedelta(days=day_index, minutes=minute)
    c = TradeCandidate("intraday", symbol, t0, t0, t0, 100, 99, 101.5, 80, 1.5, "bullish", 1.0, ("x",), 1.0)
    return TradeResult(c, t0 + timedelta(minutes=10), 100, 100 + r, r, r, r, r, "target",
                       net_risk_per_share=1.0)


def test_folds_are_chronological_and_test_windows_do_not_overlap():
    days = [date(2026, 3, 2) + timedelta(days=i) for i in range(60)]
    folds = make_folds(days, train_sessions=20, test_sessions=10)
    assert len(folds) == 4
    for a, b in zip(folds, folds[1:]):
        assert a.test[1] < b.test[0]
    assert all(f.train[1] < f.test[0] for f in folds)


def test_param_grid_cartesian_product():
    grid = param_grid(PullbackParams(), {"rsi_min": [45, 50], "max_depth_atr": [0.5, 0.75, 1.0]})
    assert len(grid) == 6 and {g.rsi_min for g in grid} == {45, 50}


def test_walk_forward_picks_on_train_and_scores_on_unseen_test():
    # Param A: great in train days 0-19, awful afterwards. Param B: steady small positive.
    a_trades = [_trade(d, 2.0 if d < 20 else -1.0) for d in range(40)]
    b_trades = [_trade(d, 0.2) for d in range(40)]
    days = [date(2026, 3, 2) + timedelta(days=i) for i in range(40)]
    folds = make_folds(days, train_sessions=20, test_sessions=20)
    out = walk_forward([("A", a_trades), ("B", b_trades)], folds, min_train_trades=10)
    fold = out["folds"][0]
    assert fold.chosen_params == "A"          # chosen from train only
    assert fold.test_mean_r < 0               # and it fails on the unseen window
    assert out["oos_summary"]["trades"] == 20


def test_walk_forward_stands_aside_without_enough_train_evidence():
    out = walk_forward([("A", [_trade(0, 1.0)])], make_folds(
        [date(2026, 3, 2) + timedelta(days=i) for i in range(10)], train_sessions=5, test_sessions=5),
        min_train_trades=30)
    assert out["oos_summary"]["trades"] == 0 and out["folds"][0].chosen_index == -1
