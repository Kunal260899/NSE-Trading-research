from __future__ import annotations

import csv
import io
import os
import re
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable
from urllib.error import URLError
from urllib.request import Request, urlopen


NIFTY200_SOURCE_URLS = (
    "https://nsearchives.nseindia.com/content/indices/ind_nifty200list.csv",
    "https://www.niftyindices.com/IndexConstituent/ind_nifty200list.csv",
)
_SYMBOL_PATTERN = re.compile(r"^[A-Z0-9&.-]+$")


def normalize_nse_symbol(value: str) -> str:
    """Normalize common NSE/Yahoo Finance symbol representations.

    Examples:
        ``nse:reliance`` -> ``RELIANCE``
        ``reliance.ns`` -> ``RELIANCE``

    Exchange-specific punctuation such as ``M&M`` and ``GVT&D`` is preserved.
    """
    if not isinstance(value, str):
        raise TypeError("symbol must be a string")

    symbol = value.strip().upper()
    if symbol.startswith("NSE:"):
        symbol = symbol[4:]
    if symbol.endswith(".NS"):
        symbol = symbol[:-3]

    if not symbol:
        raise ValueError("symbol cannot be empty")
    if not _SYMBOL_PATTERN.fullmatch(symbol):
        raise ValueError(f"invalid NSE symbol: {value!r}")
    return symbol


def _parse_enabled(value: str | None, *, default: bool = True) -> bool:
    if value is None or not value.strip():
        return default
    normalized = value.strip().lower()
    if normalized in {"true", "1", "yes", "y"}:
        return True
    if normalized in {"false", "0", "no", "n"}:
        return False
    raise ValueError(f"invalid enabled value: {value!r}")


@dataclass(frozen=True, slots=True)
class Constituent:
    symbol: str
    exchange: str = "NSE"
    enabled: bool = True

    def __post_init__(self) -> None:
        object.__setattr__(self, "symbol", normalize_nse_symbol(self.symbol))
        exchange = self.exchange.strip().upper()
        if not exchange:
            raise ValueError("exchange cannot be empty")
        object.__setattr__(self, "exchange", exchange)

    @property
    def key(self) -> tuple[str, str]:
        return (self.exchange, self.symbol)


@dataclass(frozen=True, slots=True)
class UniverseDiff:
    added: tuple[Constituent, ...]
    removed: tuple[Constituent, ...]
    unchanged: tuple[Constituent, ...]


def load_constituents_csv(
    path: str | Path,
    *,
    enabled_only: bool = True,
    expected_count: int | None = None,
) -> tuple[Constituent, ...]:
    """Load the project's normalized ``symbol,exchange,enabled`` CSV.

    ``expected_count`` validates the full file before disabled rows are filtered.
    Pass 200 when validating the complete Nifty 200 snapshot.
    """
    csv_path = Path(path)
    if not csv_path.is_file():
        raise FileNotFoundError(csv_path)

    constituents: list[Constituent] = []
    seen: set[tuple[str, str]] = set()
    with csv_path.open("r", newline="", encoding="utf-8-sig") as file:
        reader = csv.DictReader(file)
        if reader.fieldnames is None:
            raise ValueError(f"{csv_path} is empty")
        headers = {header.strip().lower() for header in reader.fieldnames if header}
        required = {"symbol", "exchange", "enabled"}
        missing = required - headers
        if missing:
            raise ValueError(f"{csv_path} is missing required columns: {sorted(missing)}")

        for row_number, row in enumerate(reader, start=2):
            try:
                lowered = {
                    (key or "").strip().lower(): (value or "").strip()
                    for key, value in row.items()
                    if key is not None
                }
                constituent = Constituent(
                    symbol=lowered.get("symbol", ""),
                    exchange=lowered.get("exchange", "NSE") or "NSE",
                    enabled=_parse_enabled(lowered.get("enabled")),
                )
            except (TypeError, ValueError) as exc:
                raise ValueError(f"{csv_path}:{row_number}: {exc}") from exc

            if constituent.key in seen:
                raise ValueError(
                    f"{csv_path}:{row_number}: duplicate constituent "
                    f"{constituent.exchange}:{constituent.symbol}"
                )
            seen.add(constituent.key)
            constituents.append(constituent)

    if expected_count is not None and len(constituents) != expected_count:
        raise ValueError(
            f"{csv_path} contains {len(constituents)} rows; expected {expected_count}"
        )

    if enabled_only:
        return tuple(item for item in constituents if item.enabled)
    return tuple(constituents)


def load_nifty200(
    path: str | Path = "config/nifty200.csv",
    *,
    enabled_only: bool = True,
) -> tuple[Constituent, ...]:
    """Load and validate the configured 200-member Nifty 200 universe."""
    return load_constituents_csv(path, enabled_only=enabled_only, expected_count=200)


def compare_constituents(
    previous: Iterable[Constituent],
    current: Iterable[Constituent],
) -> UniverseDiff:
    """Return added, removed and unchanged constituents between two snapshots."""
    previous_by_key = {item.key: item for item in previous}
    current_by_key = {item.key: item for item in current}

    added_keys = current_by_key.keys() - previous_by_key.keys()
    removed_keys = previous_by_key.keys() - current_by_key.keys()
    unchanged_keys = previous_by_key.keys() & current_by_key.keys()

    sort_key = lambda key: (key[0], key[1])
    return UniverseDiff(
        added=tuple(current_by_key[key] for key in sorted(added_keys, key=sort_key)),
        removed=tuple(previous_by_key[key] for key in sorted(removed_keys, key=sort_key)),
        unchanged=tuple(
            current_by_key[key] for key in sorted(unchanged_keys, key=sort_key)
        ),
    )


def _parse_official_constituent_csv(
    csv_text: str,
    *,
    expected_count: int,
) -> tuple[Constituent, ...]:
    reader = csv.DictReader(io.StringIO(csv_text.lstrip("\ufeff")))
    if reader.fieldnames is None:
        raise ValueError("NSE constituent download is empty")

    symbol_header = next(
        (
            header
            for header in reader.fieldnames
            if header and header.strip().lower() in {
                "symbol",
                "nse symbol",
                "index symbol",
                "trading symbol",
            }
        ),
        None,
    )
    if symbol_header is None:
        raise ValueError(
            "NSE constituent download has no recognized symbol column; "
            f"found headers: {reader.fieldnames}"
        )

    result: list[Constituent] = []
    seen: set[str] = set()
    for row_number, row in enumerate(reader, start=2):
        raw_symbol = row.get(symbol_header, "")
        symbol = normalize_nse_symbol(raw_symbol or "")
        if symbol in seen:
            raise ValueError(f"NSE constituent download contains duplicate symbol {symbol}")
        seen.add(symbol)
        result.append(Constituent(symbol=symbol, exchange="NSE", enabled=True))

    if len(result) != expected_count:
        raise ValueError(
            f"NSE constituent download contained {len(result)} symbols; "
            f"expected {expected_count}"
        )
    return tuple(result)


def refresh_nifty200_csv(
    destination: str | Path = "config/nifty200.csv",
    *,
    timeout_seconds: float = 20.0,
    expected_count: int = 200,
) -> tuple[Constituent, ...]:
    """Download the official NSE Indices constituent CSV and update the local file.

    The existing file is replaced only after the downloaded payload passes
    schema, row-count and duplicate-symbol validation.
    """
    if timeout_seconds <= 0:
        raise ValueError("timeout_seconds must be positive")
    if expected_count <= 0:
        raise ValueError("expected_count must be positive")

    request_headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 Chrome/120.0 Safari/537.36"
        ),
        "Accept": "text/csv,application/octet-stream,*/*",
        "Referer": "https://www.niftyindices.com/",
    }
    errors: list[str] = []
    payload: str | None = None

    for url in NIFTY200_SOURCE_URLS:
        request = Request(url, headers=request_headers)
        try:
            with urlopen(request, timeout=timeout_seconds) as response:
                raw = response.read()
            candidate = raw.decode("utf-8-sig")
            # Validate before accepting a response from either official endpoint.
            _parse_official_constituent_csv(candidate, expected_count=expected_count)
            payload = candidate
            break
        except (OSError, UnicodeDecodeError, URLError, ValueError) as exc:
            errors.append(f"{url}: {exc}")

    if payload is None:
        details = "; ".join(errors)
        raise RuntimeError(f"Unable to refresh Nifty 200 constituents. {details}")

    constituents = _parse_official_constituent_csv(
        payload, expected_count=expected_count
    )
    target = Path(destination)
    target.parent.mkdir(parents=True, exist_ok=True)

    temp_name: str | None = None
    try:
        with tempfile.NamedTemporaryFile(
            "w",
            newline="",
            encoding="utf-8",
            dir=target.parent,
            prefix=f".{target.name}.",
            suffix=".tmp",
            delete=False,
        ) as temp_file:
            temp_name = temp_file.name
            writer = csv.writer(temp_file, lineterminator="\n")
            writer.writerow(["symbol", "exchange", "enabled"])
            for item in constituents:
                writer.writerow([item.symbol, item.exchange, str(item.enabled).lower()])
        os.replace(temp_name, target)
    finally:
        if temp_name and os.path.exists(temp_name):
            os.unlink(temp_name)

    return constituents
