from pathlib import Path

import yaml


def test_initial_strategy_config_is_consistent():
    config_path = Path(__file__).resolve().parents[1] / "config" / "strategies.yaml"
    config = yaml.safe_load(config_path.read_text(encoding="utf-8"))

    assert config["mode"] == "paper"
    assert config["ranking"]["selection_policy"] == "sequential_reinvestment"
    assert config["ranking"]["max_concurrent_positions"] == 1
    assert config["intraday"]["enabled"] is True
    assert config["swing"]["enabled"] is True
    assert sum(config["intraday"]["scoring_weights"].values()) == 100
    assert sum(config["swing"]["scoring_weights"].values()) == 100
    assert config["market_regime"]["unknown_allow_new_longs"] is False
    assert config["risk"]["whole_shares_only"] is True
    assert config["risk"]["max_open_positions"] == 1
    assert config["alerts"]["one_position_at_a_time"] is True
