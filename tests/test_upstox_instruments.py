import gzip
import json

import pytest

from trading_assistant.providers.upstox.instruments import UpstoxInstrumentMapper


def sample_master():
    return [
        {
            "segment": "NSE_EQ",
            "exchange": "NSE",
            "instrument_type": "EQ",
            "trading_symbol": "RELIANCE",
            "instrument_key": "NSE_EQ|INE002A01018",
        },
        {
            "segment": "NSE_EQ",
            "exchange": "NSE",
            "instrument_type": "BE",
            "trading_symbol": "ABC",
            "instrument_key": "NSE_EQ|INE000A01000",
        },
        {
            "segment": "NSE_FO",
            "exchange": "NSE",
            "instrument_type": "FUT",
            "trading_symbol": "RELIANCE FUT",
            "instrument_key": "NSE_FO|123",
        },
        {
            "segment": "BSE_EQ",
            "exchange": "BSE",
            "instrument_type": "EQ",
            "trading_symbol": "RELIANCE",
            "instrument_key": "BSE_EQ|500325",
        },
    ]


def test_parse_master_filters_nse_cash_equities_and_parses_gzip():
    payload = gzip.compress(json.dumps(sample_master()).encode("utf-8"))
    mapper = UpstoxInstrumentMapper()
    parsed = mapper.parse_master(payload)

    assert [item.symbol for item in parsed] == ["RELIANCE", "ABC"]
    assert parsed[0].instrument_id == "NSE_EQ|INE002A01018"
    assert parsed[1].instrument_type == "BE"


def test_refresh_style_replacement_resolves_symbols_and_reports_missing():
    mapper = UpstoxInstrumentMapper()
    mapper.replace_master(mapper.parse_master(json.dumps(sample_master())))

    assert mapper.resolve("nse:reliance") is not None
    assert mapper.resolve_universe(["RELIANCE", "ABC"])[1].instrument_id == (
        "NSE_EQ|INE000A01000"
    )
    with pytest.raises(ValueError, match="missing configured"):
        mapper.resolve_universe(["RELIANCE", "UNKNOWN"])


def test_parse_master_rejects_unexpected_payload():
    with pytest.raises(ValueError, match="JSON array"):
        UpstoxInstrumentMapper.parse_master('{"unexpected": true}')


def test_parse_index_keys_resolves_exact_nifty_benchmark_aliases():
    records = sample_master() + [
        {
            "segment": "NSE_INDEX", "exchange": "NSE", "instrument_type": "INDEX",
            "name": "Nifty 50", "trading_symbol": "NIFTY",
            "instrument_key": "NSE_INDEX|Nifty 50",
        },
        {
            "segment": "NSE_INDEX", "exchange": "NSE", "instrument_type": "INDEX",
            "name": "Nifty 200", "trading_symbol": "NIFTY200",
            "instrument_key": "NSE_INDEX|Nifty 200",
        },
    ]
    mapper = UpstoxInstrumentMapper()
    mapper._index_keys = mapper.parse_index_keys(json.dumps(records))
    assert mapper.resolve_index("NIFTY50") == "NSE_INDEX|Nifty 50"
    assert mapper.resolve_index("Nifty 200") == "NSE_INDEX|Nifty 200"
    assert mapper.resolve_index("SENSEX") is None
