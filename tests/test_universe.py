from __future__ import annotations

import csv
from pathlib import Path

import pytest

from trading_assistant.market.universe import (
    Constituent,
    compare_constituents,
    load_constituents_csv,
    load_nifty200,
    normalize_nse_symbol,
    refresh_nifty200_csv,
)


PROJECT_ROOT = Path(__file__).resolve().parents[1]


def test_nifty200_config_has_200_unique_nse_symbols():
    constituents = load_nifty200(PROJECT_ROOT / "config" / "nifty200.csv")

    assert len(constituents) == 200
    assert len({item.symbol for item in constituents}) == 200
    assert all(item.exchange == "NSE" for item in constituents)
    assert all(item.enabled for item in constituents)


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        (" reliance ", "RELIANCE"),
        ("nse:reliance", "RELIANCE"),
        ("reliance.ns", "RELIANCE"),
        ("M&M", "M&M"),
        ("gvt&d", "GVT&D"),
        ("BAJAJ-AUTO", "BAJAJ-AUTO"),
    ],
)
def test_normalizes_nse_symbols(source, expected):
    assert normalize_nse_symbol(source) == expected


@pytest.mark.parametrize("source", ["", "NSE:", "RELIANCE/ABC", "RELIANCE EQ"])
def test_rejects_invalid_symbols(source):
    with pytest.raises(ValueError):
        normalize_nse_symbol(source)


def test_loads_enabled_and_disabled_rows(tmp_path):
    path = tmp_path / "universe.csv"
    path.write_text(
        "symbol,exchange,enabled\nRELIANCE,NSE,true\nTCS,NSE,false\n",
        encoding="utf-8",
    )

    assert [item.symbol for item in load_constituents_csv(path)] == ["RELIANCE"]
    assert [item.symbol for item in load_constituents_csv(path, enabled_only=False)] == [
        "RELIANCE",
        "TCS",
    ]


def test_rejects_duplicate_symbols(tmp_path):
    path = tmp_path / "universe.csv"
    path.write_text(
        "symbol,exchange,enabled\nRELIANCE,NSE,true\nnse:reliance,NSE,true\n",
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match="duplicate constituent"):
        load_constituents_csv(path)


def test_rejects_incorrect_expected_count(tmp_path):
    path = tmp_path / "universe.csv"
    path.write_text("symbol,exchange,enabled\nRELIANCE,NSE,true\n", encoding="utf-8")

    with pytest.raises(ValueError, match="expected 200"):
        load_nifty200(path)


def test_compares_constituent_snapshots():
    previous = [
        Constituent("RELIANCE"),
        Constituent("TCS"),
        Constituent("INFY"),
    ]
    current = [
        Constituent("RELIANCE"),
        Constituent("INFY"),
        Constituent("HDFCBANK"),
    ]

    diff = compare_constituents(previous, current)

    assert [item.symbol for item in diff.added] == ["HDFCBANK"]
    assert [item.symbol for item in diff.removed] == ["TCS"]
    assert [item.symbol for item in diff.unchanged] == ["INFY", "RELIANCE"]


class _FakeResponse:
    def __init__(self, payload: bytes):
        self.payload = payload

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, traceback):
        return False

    def read(self):
        return self.payload


def test_refreshes_local_csv_from_official_format(tmp_path, monkeypatch):
    import trading_assistant.market.universe as universe_module

    payload = (
        "Company Name,Industry,Symbol,Series,ISIN Code\n"
        "Reliance Industries,Energy,RELIANCE,EQ,INE002A01018\n"
        "Tata Consultancy Services,IT,TCS,EQ,INE467B01029\n"
    ).encode("utf-8")
    monkeypatch.setattr(
        universe_module, "urlopen", lambda request, timeout: _FakeResponse(payload)
    )

    destination = tmp_path / "config" / "nifty200.csv"
    refreshed = refresh_nifty200_csv(destination, expected_count=2)

    assert [item.symbol for item in refreshed] == ["RELIANCE", "TCS"]
    with destination.open(newline="", encoding="utf-8") as file:
        rows = list(csv.DictReader(file))
    assert rows == [
        {"symbol": "RELIANCE", "exchange": "NSE", "enabled": "true"},
        {"symbol": "TCS", "exchange": "NSE", "enabled": "true"},
    ]


def test_refresh_does_not_overwrite_file_on_invalid_download(tmp_path, monkeypatch):
    import trading_assistant.market.universe as universe_module

    invalid_payload = b"Company Name,Industry,Symbol\nReliance,Energy,RELIANCE\n"
    monkeypatch.setattr(
        universe_module,
        "urlopen",
        lambda request, timeout: _FakeResponse(invalid_payload),
    )

    destination = tmp_path / "nifty200.csv"
    original = "symbol,exchange,enabled\nTCS,NSE,true\n"
    destination.write_text(original, encoding="utf-8")

    with pytest.raises(RuntimeError, match="Unable to refresh"):
        refresh_nifty200_csv(destination, expected_count=2)

    assert destination.read_text(encoding="utf-8") == original
