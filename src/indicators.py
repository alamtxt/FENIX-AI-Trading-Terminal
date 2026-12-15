
import numpy as np
import pandas as pd


def add_advanced_indicators(df: pd.DataFrame) -> pd.DataFrame:
    required = ["Open", "High", "Low", "Close", "Volume"]

    if df is None or not isinstance(df, pd.DataFrame) or df.empty:
        raise ValueError("Empty OHLCV data")

    if not set(required).issubset(df.columns):
        raise ValueError("Missing OHLCV columns")

    out = df.copy()

    for col in required:
        out[col] = pd.to_numeric(out[col], errors="coerce")

    values = out[required].to_numpy(dtype=float)

    if not np.isfinite(values).all():
        raise ValueError("OHLCV contains NaN or infinite values")

    if (out["Close"] <= 0).any():
        raise ValueError("Close price must be positive")

    if (out["Volume"] < 0).any():
        raise ValueError("Volume cannot be negative")

    if (out["High"] < out["Low"]).any():
        raise ValueError("High cannot be below Low")

    if (
        (out["High"] < out["Open"])
        | (out["High"] < out["Close"])
        | (out["Low"] > out["Open"])
        | (out["Low"] > out["Close"])
    ).any():
        raise ValueError("Invalid OHLC candle")

    close = out["Close"].astype(float)
    high = out["High"].astype(float)
    low = out["Low"].astype(float)
    volume = out["Volume"].astype(float)

    # ==========================================
    # EMA
    # ==========================================

    for period in (9, 21, 50, 200):
        out[f"ema_{period}"] = close.ewm(
            span=period,
            adjust=False,
            min_periods=period
        ).mean()

    # ==========================================
    # TRUE RANGE AND ATR
    # ==========================================

    previous_close = close.shift(1)

    tr = pd.concat(
        [
            high - low,
            (high - previous_close).abs(),
            (low - previous_close).abs()
        ],
        axis=1
    ).max(axis=1)

    atr = tr.ewm(
        alpha=1 / 14,
        adjust=False,
        min_periods=14
    ).mean()

    out["atr"] = atr
    out["atr_pct"] = (
        atr / close.replace(0, np.nan)
    ) * 100

    # ==========================================
    # RSI - SAFE WILDER CALCULATION
    # ==========================================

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

    rsi = 100 - (100 / (1 + rs))

    # Continuous upward movement: RSI = 100.
    rsi = rsi.mask(
        (avg_loss == 0) & (avg_gain > 0),
        100.0
    )

    # Continuous downward movement: RSI = 0.
    rsi = rsi.mask(
        (avg_gain == 0) & (avg_loss > 0),
        0.0
    )

    # No price movement: neutral RSI.
    rsi = rsi.mask(
        (avg_gain == 0) & (avg_loss == 0),
        50.0
    )

    out["rsi"] = rsi

    # ==========================================
    # MACD
    # ==========================================

    ema12 = close.ewm(
        span=12,
        adjust=False,
        min_periods=12
    ).mean()

    ema26 = close.ewm(
        span=26,
        adjust=False,
        min_periods=26
    ).mean()

    out["macd"] = ema12 - ema26

    out["macd_signal"] = out["macd"].ewm(
        span=9,
        adjust=False,
        min_periods=9
    ).mean()

    out["macd_hist"] = (
        out["macd"] - out["macd_signal"]
    )

    # ==========================================
    # ADX AND DIRECTIONAL INDICATORS
    # ==========================================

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

    plus_di = (
        100 * smoothed_plus / atr.replace(0, np.nan)
    )

    minus_di = (
        100 * smoothed_minus / atr.replace(0, np.nan)
    )

    di_sum = (plus_di + minus_di).replace(0, np.nan)

    dx = (
        100 * (plus_di - minus_di).abs() / di_sum
    )

    out["plus_di"] = plus_di
    out["minus_di"] = minus_di
    out["dx"] = dx

    out["adx"] = dx.ewm(
        alpha=1 / 14,
        adjust=False,
        min_periods=14
    ).mean()

    # ==========================================
    # ROLLING VWAP PROXY
    # Note: This is not session VWAP.
    # ==========================================

    typical_price = (high + low + close) / 3

    rolling_volume = volume.rolling(
        window=20,
        min_periods=20
    ).sum()

    rolling_value = (
        typical_price * volume
    ).rolling(
        window=20,
        min_periods=20
    ).sum()

    out["vwap"] = (
        rolling_value / rolling_volume.replace(0, np.nan)
    )

    # ==========================================
    # VOLUME RATIO
    # ==========================================

    out["vol_sma"] = volume.rolling(
        window=20,
        min_periods=20
    ).mean()

    out["vol_ratio"] = (
        volume / out["vol_sma"].replace(0, np.nan)
    )

    # ==========================================
    # BOLLINGER BANDS
    # ==========================================

    out["bb_mid"] = close.rolling(
        window=20,
        min_periods=20
    ).mean()

    std = close.rolling(
        window=20,
        min_periods=20
    ).std()

    out["bb_upper"] = out["bb_mid"] + 2 * std
    out["bb_lower"] = out["bb_mid"] - 2 * std

    # ==========================================
    # KELTNER CHANNEL
    # ==========================================

    out["kc_upper"] = out["bb_mid"] + 1.5 * atr
    out["kc_lower"] = out["bb_mid"] - 1.5 * atr

    out["is_squeeze"] = (
        (out["bb_upper"] < out["kc_upper"])
        & (out["bb_lower"] > out["kc_lower"])
    )

    # ==========================================
    # PREVIOUS SWING LEVELS
    # ==========================================

    out["swing_high"] = high.shift(1).rolling(
        window=20,
        min_periods=20
    ).max()

    out["swing_low"] = low.shift(1).rolling(
        window=20,
        min_periods=20
    ).min()

    # ==========================================
    # CANDLE ANALYSIS
    # ==========================================

    candle_range = (high - low).replace(0, np.nan)

    out["body_pct"] = (
        (close - out["Open"]).abs()
        / candle_range
    ) * 100

    out["close_position"] = (
        (close - low) / candle_range
    )

    # ==========================================
    # RETURNS AND VOLATILITY
    # ==========================================

    out["return_pct"] = close.pct_change() * 100

    out["volatility_20"] = out["return_pct"].rolling(
        window=20,
        min_periods=20
    ).std()

    # ==========================================
    # FINAL CLEANUP
    # ==========================================

    out.replace(
        [np.inf, -np.inf],
        np.nan,
        inplace=True
    )

    return out
