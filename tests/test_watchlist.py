
import csv
import json
from datetime import datetime, timedelta, timezone

import pytest

import main


UTC = timezone.utc


def make_symbols(count=150):
    return [f"TEST{i:03d}" for i in range(count)]


def make_csv(count=150):
    rows = ["Symbol,Company Name,Industry"]

    for symbol in make_symbols(count):
        rows.append(f"{symbol},{symbol} Limited,Technology")

    return "\n".join(rows)


def test_normalize_symbol():
    assert main.normalize_symbol("RELIANCE") == "RELIANCE.NS"
    assert main.normalize_symbol("reliance.ns") == "RELIANCE.NS"
    assert main.normalize_symbol("ABC.BO") is None
    assert main.normalize_symbol("") is None


def test_validate_official_150_symbols():
    result = main.validate_official_symbols(
        make_symbols(150),
        "TEST"
    )

    assert len(result) == 150
    assert result[0].endswith(".NS")


def test_validate_rejects_small_universe():
    with pytest.raises(ValueError):
        main.validate_official_symbols(
            make_symbols(58),
            "TEST"
        )


def test_validate_removes_duplicates():
    symbols = make_symbols(150)
    symbols.append(symbols[0])

    result = main.validate_official_symbols(
        symbols,
        "TEST"
    )

    assert len(result) == 150


def test_parse_valid_csv():
    result = main.parse_nifty_csv(make_csv().encode("utf-8"))

    assert len(result) == 150
    assert "TEST000.NS" in result


def test_parse_html_rejected():
    with pytest.raises(ValueError):
        main.parse_nifty_csv(
            b"<html><body>Access denied</body></html>"
        )


def test_parse_empty_csv_rejected():
    with pytest.raises(ValueError):
        main.parse_nifty_csv(b"")


def test_parse_csv_missing_symbol_column():
    content = (
        "Company Name,Industry\n"
        "Example Limited,Technology\n"
    )

    with pytest.raises(ValueError):
        main.parse_nifty_csv(content)


def test_parse_nse_payload():
    payload = {
        "data": [
            {"symbol": symbol}
            for symbol in make_symbols(150)
        ]
    }

    result = main.parse_nse_index_payload(payload)

    assert len(result) == 150
    assert "TEST001.NS" in result


def test_parse_nse_invalid_payload():
    with pytest.raises(ValueError):
        main.parse_nse_index_payload(
            {"message": "Access denied"}
        )


def test_save_and_load_official_cache(tmp_path, monkeypatch):
    cache_path = tmp_path / "nifty200_symbols.json"

    monkeypatch.setattr(
        main,
        "NIFTY200_CACHE",
        cache_path
    )

    symbols = main.validate_official_symbols(
        make_symbols(150),
        "TEST"
    )

    main.save_official_cache(
        symbols,
        "TEST_SOURCE"
    )

    loaded = main.load_valid_cache()

    assert loaded == symbols
    assert len(loaded) == 150


def test_cache_rejects_unverified_universe(tmp_path, monkeypatch):
    cache_path = tmp_path / "nifty200_symbols.json"

    monkeypatch.setattr(
        main,
        "NIFTY200_CACHE",
        cache_path
    )

    cache_path.write_text(
        json.dumps({
            "updated_at": datetime.now(UTC).isoformat(),
            "source": "UNKNOWN",
            "universe_type": "UNVERIFIED",
            "count": 150,
            "symbols": make_symbols(150)
        }),
        encoding="utf-8"
    )

    assert main.load_valid_cache() is None


def test_cache_rejects_expired_data(tmp_path, monkeypatch):
    cache_path = tmp_path / "nifty200_symbols.json"

    monkeypatch.setattr(
        main,
        "NIFTY200_CACHE",
        cache_path
    )

    old_time = (
        datetime.now(UTC) - timedelta(days=45)
    ).isoformat()

    cache_path.write_text(
        json.dumps({
            "updated_at": old_time,
            "source": "TEST_SOURCE",
            "universe_type": "OFFICIAL_NIFTY200",
            "count": 150,
            "symbols": make_symbols(150)
        }),
        encoding="utf-8"
    )

    assert main.load_valid_cache() is None
