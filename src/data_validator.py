import numpy as np
import pandas as pd

REQUIRED = [
    "Open",
    "High",
    "Low",
    "Close",
    "Volume"
]


def normalize_ohlcv(df):
    if df is None or not isinstance(df, pd.DataFrame):
        return None

    if df.empty:
        return None

    out = df.copy()

    if isinstance(out.columns, pd.MultiIndex):
        out.columns = out.columns.get_level_values(0)

    out.columns = [
        str(col).strip().capitalize()
        for col in out.columns
    ]

    if not set(REQUIRED).issubset(out.columns):
        return None

    for col in REQUIRED:
        out[col] = pd.to_numeric(
            out[col],
            errors="coerce"
        )

    out = out.dropna(subset=REQUIRED)

    if not isinstance(out.index, pd.DatetimeIndex):
        out.index = pd.to_datetime(
            out.index,
            errors="coerce"
        )

    out = out[~out.index.isna()]

    out = out[
        ~out.index.duplicated(keep="last")
    ].sort_index()

    if out.empty:
        return None

    return out[REQUIRED]


def validate_ohlcv(df, min_rows=30):
    out = normalize_ohlcv(df)

    if out is None:
        return False, "Invalid or missing OHLCV data"

    if len(out) < min_rows:
        return False, (
            f"Insufficient candles: {len(out)}; "
            f"required: {min_rows}"
        )

    values = out[REQUIRED].to_numpy(dtype=float)

    if not np.isfinite(values).all():
        return False, "Non-finite market data"

    prices = out[
        ["Open", "High", "Low", "Close"]
    ]

    if (prices <= 0).any().any():
        return False, "Non-positive price"

    if (out["Volume"] < 0).any():
        return False, "Negative volume"

    invalid = (
        (out["High"] < out["Low"])
        | (out["High"] < out["Open"])
        | (out["High"] < out["Close"])
        | (out["Low"] > out["Open"])
        | (out["Low"] > out["Close"])
    )

    if invalid.any():
        return False, "Invalid candle structure"

    return True, out


def is_data_fresh(df, max_age_minutes=30, now=None):
    if df is None or df.empty:
        return False, "No candles"

    try:
        latest = pd.Timestamp(df.index[-1])

        if latest.tzinfo is None:
            latest = latest.tz_localize("UTC")
        else:
            latest = latest.tz_convert("UTC")

        current = (
            pd.Timestamp.now(tz="UTC")
            if now is None
            else pd.Timestamp(now)
        )

        if current.tzinfo is None:
            current = current.tz_localize("UTC")
        else:
            current = current.tz_convert("UTC")

        age = (
            current - latest
        ).total_seconds() / 60

        if age < -2:
            return False, "Future candle timestamp"

        if age > max_age_minutes:
            return False, (
                f"Stale data: {age:.1f} minutes old"
            )

        return True, f"Fresh data: {age:.1f} minutes old"

    except Exception as exc:
        return False, f"Timestamp validation failed: {exc}"


def validate_market_data(
    df,
    min_rows=30,
    max_age_minutes=30,
    now=None
):
    valid, result = validate_ohlcv(
        df,
        min_rows=min_rows
    )

    if not valid:
        return False, result

    fresh, message = is_data_fresh(
        result,
        max_age_minutes=max_age_minutes,
        now=now
    )

    if not fresh:
        return False, message

    return True, result
