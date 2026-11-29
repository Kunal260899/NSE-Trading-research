from __future__ import annotations

import csv
from pathlib import Path


def test_nifty200_config_has_200_unique_nse_symbols():
    csv_path = Path(__file__).resolve().parents[1] / "config" / "nifty200.csv"

    with csv_path.open(newline="", encoding="utf-8") as file:
        reader = csv.DictReader(file)
        assert reader.fieldnames == ["symbol", "exchange", "enabled"]
        rows = list(reader)

    symbols = [row["symbol"].strip() for row in rows]
    assert len(rows) == 200
    assert len(set(symbols)) == 200
    assert all(symbol for symbol in symbols)
    assert all(row["exchange"] == "NSE" for row in rows)
    assert all(row["enabled"].lower() == "true" for row in rows)
