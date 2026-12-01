import numpy as np
import pandas as pd


def add_advanced_indicators(df: pd.DataFrame) -> pd.DataFrame:
    out = df.copy()
    close = out["Close"]
    high = out["High"]
    low = out["Low"]
    volume = out["Volume"]

    # Moving Averages
    out["ema_fast"] = close.ewm(span=20, adjust=False).mean()
    out["ema_slow"] = close.ewm(span=50, adjust=False).mean()
    out["ema_trend"] = close.ewm(span=200, adjust=False).mean()

    # Cumulative / Session VWAP approximation
    typical_price = (high + low + close) / 3
    out["vwap"] = (typical_price * volume).cumsum() / volume.cumsum().replace(
        0, np.nan
    )

    # RSI
    delta = close.diff()
    gain = delta.clip(lower=0).rolling(14).mean()
    loss = (-delta.clip(upper=0)).rolling(14).mean()
    rs = gain / loss.replace(0, np.nan)
    out["rsi"] = 100 - (100 / (1 + rs))

    # ATR
    tr = pd.concat(
        [
            high - low,
            (high - close.shift(1)).abs(),
            (low - close.shift(1)).abs(),
        ],
        axis=1,
    ).max(axis=1)
    out["atr"] = tr.rolling(14).mean()
    out["atr_pct"] = (out["atr"] / close.replace(0, np.nan)) * 100

    # Volume Ratio
    out["vol_sma"] = volume.rolling(20).mean()
    out["vol_ratio"] = volume / out["vol_sma"].replace(0, np.nan)

    # Bollinger Bands & Keltner Channels (Squeeze Detection)
    out["bb_mid"] = close.rolling(20).mean()
    std = close.rolling(20).std()
    out["bb_upper"] = out["bb_mid"] + (2 * std)
    out["bb_lower"] = out["bb_mid"] - (2 * std)

    out["kc_upper"] = out["bb_mid"] + (1.5 * out["atr"])
    out["kc_lower"] = out["bb_mid"] - (1.5 * out["atr"])

    out["is_squeeze"] = (out["bb_upper"] < out["kc_upper"]) & (
        out["bb_lower"] > out["kc_lower"]
    )

    # Market Structure (Swing Points)
    out["swing_high"] = high.rolling(5).max()
    out["swing_low"] = low.rolling(5).min()

    return out
