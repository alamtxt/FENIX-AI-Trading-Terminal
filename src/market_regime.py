
import numpy as np
import pandas as pd


def classify_market(df):
    if df is None or len(df) < 60:
        return {
            "regime": "UNKNOWN",
            "confidence": 0,
            "allow_trend_signals": False,
            "reason": "Insufficient data"
        }

    close = df["Close"].astype(float)
    high = df["High"].astype(float)
    low = df["Low"].astype(float)

    ema20 = close.ewm(span=20, adjust=False).mean()
    ema50 = close.ewm(span=50, adjust=False).mean()

    tr = pd.concat([
        high - low,
        (high - close.shift()).abs(),
        (low - close.shift()).abs()
    ], axis=1).max(axis=1)

    atr = tr.rolling(14).mean()
    atr_pct = (atr / close) * 100

    latest = len(df) - 1

    price = close.iloc[latest]
    e20 = ema20.iloc[latest]
    e50 = ema50.iloc[latest]
    volatility = atr_pct.iloc[latest]

    if not np.isfinite([price, e20, e50, volatility]).all():
        return {
            "regime": "UNKNOWN",
            "confidence": 0,
            "allow_trend_signals": False,
            "reason": "Invalid indicator values"
        }

    slope = (e20 - ema20.iloc[-6]) / max(price, 1e-9) * 100

    if volatility >= 2.0:
        regime = "HIGH_VOLATILITY"
        confidence = 80
        allow = False
        reason = "Volatility is elevated"

    elif price > e20 > e50 and slope > 0.05:
        regime = "BULL_TREND"
        confidence = 75
        allow = True
        reason = "Price and EMA structure bullish"

    elif price < e20 < e50 and slope < -0.05:
        regime = "BEAR_TREND"
        confidence = 75
        allow = True
        reason = "Price and EMA structure bearish"

    else:
        regime = "RANGE"
        confidence = 65
        allow = False
        reason = "No clear directional trend"

    return {
        "regime": regime,
        "confidence": confidence,
        "allow_trend_signals": allow,
        "atr_pct": round(float(volatility), 3),
        "ema_slope_pct": round(float(slope), 3),
        "reason": reason
    }
