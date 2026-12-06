import numpy as np
import pandas as pd


def add_advanced_indicators(df: pd.DataFrame) -> pd.DataFrame:
    required = ["Open", "High", "Low", "Close", "Volume"]

    if df is None or df.empty:
        raise ValueError("Empty OHLCV data")

    if not set(required).issubset(df.columns):
        raise ValueError("Missing OHLCV columns")

    out = df.copy()

    for col in required:
        out[col] = pd.to_numeric(out[col], errors="coerce")

    if out[required].isna().any().any():
        raise ValueError("Invalid OHLCV values")

    close = out["Close"].astype(float)
    high = out["High"].astype(float)
    low = out["Low"].astype(float)
    volume = out["Volume"].astype(float)

    # EMA
    for period in (9, 21, 50, 200):
        out[f"ema_{period}"] = close.ewm(
            span=period,
            adjust=False,
            min_periods=period
        ).mean()

    # True Range
    previous_close = close.shift(1)

    tr = pd.concat(
        [
            high - low,
            (high - previous_close).abs(),
            (low - previous_close).abs()
        ],
        axis=1
    ).max(axis=1)

    # ATR - Wilder smoothing
    atr = tr.ewm(
        alpha=1 / 14,
        adjust=False,
        min_periods=14
    ).mean()

    out["atr"] = atr
    out["atr_pct"] = atr / close.replace(0, np.nan) * 100

    # RSI - Wilder smoothing
    delta = close.diff()

    gain = delta.clip(lower=0)
    loss = -delta.clip(upper=0)

    avg_gain = gain.ewm(
        alpha=1 / 14,
        adjust=False,
        min_periods=14
    ).mean()

    avg_loss = loss.ewm(
        alpha=1 / 14,
        adjust=False,
        min_periods=14
    ).mean()

    rs = avg_gain / avg_loss.replace(0, np.nan)

    out["rsi"] = 100 - (100 / (1 + rs))

    # MACD
    ema12 = close.ewm(
        span=12,
        adjust=False
    ).mean()

    ema26 = close.ewm(
        span=26,
        adjust=False
    ).mean()

    out["macd"] = ema12 - ema26

    out["macd_signal"] = out["macd"].ewm(
        span=9,
        adjust=False
    ).mean()

    out["macd_hist"] = (
        out["macd"] - out["macd_signal"]
    )

    # ADX - correct directional movement calculation
    up_move = high.diff()
    down_move = -low.diff()

    plus_dm = pd.Series(
        np.where(
            (up_move > down_move) & (up_move > 0),
            up_move,
            0.0
        ),
        index=out.index
    )

    minus_dm = pd.Series(
        np.where(
            (down_move > up_move) & (down_move > 0),
            down_move,
            0.0
        ),
        index=out.index
    )

    smoothed_plus = plus_dm.ewm(
        alpha=1 / 14,
        adjust=False,
        min_periods=14
    ).mean()

    smoothed_minus = minus_dm.ewm(
        alpha=1 / 14,
        adjust=False,
        min_periods=14
    ).mean()

    plus_di = 100 * smoothed_plus / atr.replace(0, np.nan)
    minus_di = 100 * smoothed_minus / atr.replace(0, np.nan)

    dx = (
        100 * (plus_di - minus_di).abs()
        / (plus_di + minus_di).replace(0, np.nan)
    )

    out["plus_di"] = plus_di
    out["minus_di"] = minus_di

    out["adx"] = dx.ewm(
        alpha=1 / 14,
        adjust=False,
        min_periods=14
    ).mean()

    # Rolling VWAP proxy
    typical_price = (high + low + close) / 3

    volume_sum = volume.rolling(20).sum().replace(
        0, np.nan
    )

    out["vwap"] = (
        (typical_price * volume).rolling(20).sum()
        / volume_sum
    )

    # Volume ratio
    out["vol_sma"] = volume.rolling(20).mean()

    out["vol_ratio"] = (
        volume / out["vol_sma"].replace(0, np.nan)
    )

    # Bollinger Bands
    out["bb_mid"] = close.rolling(20).mean()

    std = close.rolling(20).std()

    out["bb_upper"] = out["bb_mid"] + 2 * std
    out["bb_lower"] = out["bb_mid"] - 2 * std

    # Keltner Channel
    out["kc_upper"] = out["bb_mid"] + 1.5 * atr
    out["kc_lower"] = out["bb_mid"] - 1.5 * atr

    out["is_squeeze"] = (
        (out["bb_upper"] < out["kc_upper"])
        & (out["bb_lower"] > out["kc_lower"])
    )

    # Previous completed swing levels
    out["swing_high"] = (
        high.shift(1).rolling(20).max()
    )

    out["swing_low"] = (
        low.shift(1).rolling(20).min()
    )

    # Candle information
    candle_range = (high - low).replace(0, np.nan)

    out["body_pct"] = (
        (close - out["Open"]).abs()
        / candle_range * 100
    )

    out["close_position"] = (
        (close - low) / candle_range
    )

    # Returns and volatility
    out["return_pct"] = close.pct_change() * 100

    out["volatility_20"] = (
        out["return_pct"].rolling(20).std()
    )

    return out.replace(
        [np.inf, -np.inf],
        np.nan
    )
