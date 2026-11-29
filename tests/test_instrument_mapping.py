from __future__ import annotations

import pytest

from trading_assistant.market.instruments import Instrument
from trading_assistant.providers.instrument_mapping import (
    InMemoryInstrumentMapper,
    InstrumentMapper,
    ProviderInstrument,
)


def test_canonical_instrument_normalizes_exchange_symbol():
    instrument = Instrument(
        symbol="nse:reliance",
        exchange="nse",
        isin="ine002a01018",
        company_name=" Reliance Industries Limited ",
    )

    assert instrument.symbol == "RELIANCE"
    assert instrument.exchange == "NSE"
    assert instrument.trading_symbol == "RELIANCE"
    assert instrument.isin == "INE002A01018"
    assert instrument.company_name == "Reliance Industries Limited"


def test_provider_instrument_mapping_resolves_normalized_symbol():
    mapper = InMemoryInstrumentMapper("upstox")
    instrument = ProviderInstrument(
        provider="UPSTOX",
        symbol="RELIANCE",
        exchange="NSE",
        instrument_id="NSE_EQ|INE002A01018",
        trading_symbol="RELIANCE",
        segment="NSE_EQ",
    )

    assert isinstance(mapper, InstrumentMapper)
    assert mapper.replace_master([instrument]) == 1
    resolved = mapper.resolve("nse:reliance.ns")

    assert resolved == instrument
    assert resolved.instrument_id == "NSE_EQ|INE002A01018"


def test_mapper_is_provider_scoped():
    mapper = InMemoryInstrumentMapper("breeze")
    instrument = ProviderInstrument(
        provider="upstox",
        symbol="TCS",
        exchange="NSE",
        instrument_id="NSE_EQ|INE467B01029",
        trading_symbol="TCS",
    )

    with pytest.raises(ValueError, match="expected provider"):
        mapper.replace_master([instrument])


def test_mapper_replacement_is_atomic_on_duplicate():
    mapper = InMemoryInstrumentMapper("breeze")
    existing = ProviderInstrument(
        provider="breeze",
        symbol="RELIANCE",
        exchange="NSE",
        instrument_id="NSE_RELIANCE-EQ",
        trading_symbol="RELIANCE",
    )
    mapper.replace_master([existing])

    duplicate = ProviderInstrument(
        provider="breeze",
        symbol="reliance",
        exchange="nse",
        instrument_id="NSE_RELIANCE-EQ-ALT",
        trading_symbol="RELIANCE",
    )
    with pytest.raises(ValueError, match="duplicate provider"):
        mapper.replace_master([existing, duplicate])

    assert mapper.resolve("RELIANCE") == existing
