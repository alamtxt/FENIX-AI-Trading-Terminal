import numpy as np
import pandas as pd


def add_advanced_indicators(df: pd.DataFrame) -> pd.DataFrame:
    """Technical indicators optimized for high-probability multi-timeframe signals."""
    out = df.copy()
    close = out["Close"]
    high = out["High"]
    low = out["Low"]
    volume = out["Volume"]

    # EMAs
    out["ema_9"] = close.ewm(span=9, adjust=False).mean()
    out["ema_21"] = close.ewm(span=21, adjust=False).mean()
    out["ema_50"] = close.ewm(span=50, adjust=False).mean()
    out["ema_200"] = close.ewm(span=200, adjust=False).mean()

    # Rolling VWAP
    typical = (high + low + close) / 3
    vol_sum = volume.rolling(20).sum().replace(0, np.nan)
    out["vwap"] = (typical * volume).rolling(20).sum() / vol_sum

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

    # Bollinger & Squeeze
    out["bb_mid"] = close.rolling(20).mean()
    std = close.rolling(20).std()
    out["bb_upper"] = out["bb_mid"] + 2 * std
    out["bb_lower"] = out["bb_mid"] - 2 * std
    out["kc_upper"] = out["bb_mid"] + 1.5 * out["atr"]
    out["kc_lower"] = out["bb_mid"] - 1.5 * out["atr"]
    out["is_squeeze"] = (out["bb_upper"] < out["kc_upper"]) & (out["bb_lower"] > out["kc_lower"])

    # MACD
    ema12 = close.ewm(span=12, adjust=False).mean()
    ema26 = close.ewm(span=26, adjust=False).mean()
    out["macd"] = ema12 - ema26
    out["macd_signal"] = out["macd"].ewm(span=9, adjust=False).mean()
    out["macd_hist"] = out["macd"] - out["macd_signal"]

    # ADX
    plus_dm = high.diff()
    minus_dm = -low.diff()
    plus_dm = plus_dm.where((plus_dm > minus_dm) & (plus_dm > 0), 0.0)
    minus_dm = minus_dm.where((minus_dm > plus_dm) & (minus_dm > 0), 0.0)
    atr14 = out["atr"]
    plus_di = 100 * (plus_dm.rolling(14).mean() / atr14.replace(0, np.nan))
    minus_di = 100 * (minus_dm.rolling(14).mean() / atr14.replace(0, np.nan))
    dx = (abs(plus_di - minus_di) / (plus_di + minus_di).replace(0, np.nan)) * 100
    out["adx"] = dx.rolling(14).mean()

    # Swings
    out["swing_high"] = high.rolling(5).max()
    out["swing_low"] = low.rolling(5).min()

    return out
