
import pandas as pd

from src.strategy import (
    normalize_ohlcv,
    _resample_20m,
    _last_completed_position,
)


def sample_ohlcv(index=None):
    if index is None:
        index = pd.date_range(
            "2026-12-01 09:15",
            periods=8,
            freq="5min",
            tz="Asia/Kolkata",
        )

    return pd.DataFrame(
        {
            "Open": [100, 101, 102, 103, 104, 105, 106, 107],
            "High": [102, 103, 104, 105, 106, 107, 108, 109],
            "Low": [99, 100, 101, 102, 103, 104, 105, 106],
            "Close": [101, 102, 103, 104, 105, 106, 107, 108],
            "Volume": [1000] * 8,
        },
        index=index,
    )


def test_normalize_valid_ohlcv():
    result = normalize_ohlcv(sample_ohlcv())

    assert result is not None
    assert len(result) == 8
    assert list(result.columns) == [
        "Open", "High", "Low", "Close", "Volume"
    ]


def test_normalize_lowercase_columns():
    data = sample_ohlcv()
    data.columns = [column.lower() for column in data.columns]

    result = normalize_ohlcv(data)

    assert result is not None
    assert "Close" in result.columns


def test_normalize_rejects_invalid_high_low():
    data = sample_ohlcv()
    data.iloc[0, data.columns.get_loc("High")] = 90

    result = normalize_ohlcv(data)

    assert result is not None
    assert len(result) == 7


def test_normalize_empty_data():
    assert normalize_ohlcv(pd.DataFrame()) is None


def test_normalize_missing_columns():
    data = sample_ohlcv()[["Open", "Close"]]

    assert normalize_ohlcv(data) is None


def test_normalize_removes_duplicate_timestamps():
    data = sample_ohlcv()
    data = pd.concat([data, data.iloc[[0]]])

    result = normalize_ohlcv(data)

    assert result is not None
    assert result.index.is_unique


def test_resample_20m_complete_candles():
    index = pd.date_range(
        "2026-12-01 09:15",
        periods=8,
        freq="5min",
        tz="Asia/Kolkata",
    )

    result = _resample_20m(sample_ohlcv(index))

    assert result is not None
    assert len(result) == 2
    assert result.iloc[0]["Open"] == 100
    assert result.iloc[0]["Close"] == 104
    assert result.iloc[0]["Volume"] == 4000


def test_resample_20m_rejects_incomplete_interval():
    index = pd.date_range(
        "2026-12-01 09:15",
        periods=3,
        freq="5min",
        tz="Asia/Kolkata",
    )

    result = _resample_20m(sample_ohlcv(index))

    assert result is None


def test_last_completed_position_empty():
    assert _last_completed_position(
        pd.DataFrame(),
        "5m"
    ) is None


def test_last_completed_position_unknown_timeframe():
    data = sample_ohlcv()

    result = _last_completed_position(
        data,
        "unknown"
    )

    assert result == len(data) - 2
