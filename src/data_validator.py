
import pandas as pd
import numpy as np

REQUIRED = ["Open", "High", "Low", "Close", "Volume"]


def validate_ohlcv(df, min_rows=30):
    if df is None or not isinstance(df, pd.DataFrame):
        return False, "No dataframe received"

    if df.empty:
        return False, "Empty market data"

    missing = [c for c in REQUIRED if c not in df.columns]
    if missing:
        return False, f"Missing columns: {missing}"

    if len(df) < min_rows:
        return False, f"Insufficient candles: {len(df)}"

    out = df.copy()

    for col in REQUIRED:
        out[col] = pd.to_numeric(out[col], errors="coerce")

    if out[REQUIRED].isna().any().any():
        return False, "Missing or non-numeric OHLCV values"

    if not np.isfinite(out[REQUIRED].to_numpy()).all():
        return False, "Infinite market values"

    if (out[["Open", "High", "Low", "Close"]] <= 0).any().any():
        return False, "Non-positive price detected"

    if (out["Volume"] < 0).any():
        return False, "Negative volume detected"

    invalid = (
        (out["High"] < out["Low"])
        | (out["High"] < out["Open"])
        | (out["High"] < out["Close"])
        | (out["Low"] > out["Open"])
        | (out["Low"] > out["Close"])
    )

    if invalid.any():
        return False, "Invalid OHLC candle structure"

    out = out[~out.index.duplicated(keep="last")]
    out = out.sort_index()

    if len(out) < min_rows:
        return False, "Insufficient unique candles"

    return True, out


def is_data_fresh(df, max_age_minutes=30, now=None):
    if df is None or df.empty:
        return False, "No candles"

    try:
        latest = pd.Timestamp(df.index[-1])

        if latest.tzinfo is None:
            latest = latest.tz_localize("UTC")

        current = pd.Timestamp.now(tz="UTC") if now is None else pd.Timestamp(now)

        if current.tzinfo is None:
            current = current.tz_localize("UTC")
        else:
            current = current.tz_convert("UTC")

        age = (current - latest.tz_convert("UTC")).total_seconds() / 60

        if age < -2:
            return False, "Candle timestamp is in the future"

        if age > max_age_minutes:
            return False, f"Stale data: {age:.1f} minutes old"

        return True, f"Fresh data: {age:.1f} minutes old"

    except Exception as exc:
        return False, f"Timestamp validation error: {exc}"


def validate_market_data(df, min_rows=30, max_age_minutes=30):
    ok, result = validate_ohlcv(df, min_rows=min_rows)

    if not ok:
        return False, result

    fresh, message = is_data_fresh(
        result,
        max_age_minutes=max_age_minutes
    )

    if not fresh:
        return False, message

    return True, result
