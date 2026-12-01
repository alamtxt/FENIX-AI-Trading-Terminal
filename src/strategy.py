from dataclasses import dataclass
import pandas as pd
import yfinance as yf
from src.indicators import add_advanced_indicators


@dataclass
class TradeSignal:
    symbol: str
    side: str
    score: int
    max_score: int
    price: float
    stop_loss: float
    target: float
    rr_ratio: float
    reason: str


def _fetch_ohlcv(
    symbol: str, interval: str, period: str
) -> pd.DataFrame | None:
    df = yf.download(
        symbol,
        interval=interval,
        period=period,
        progress=False,
        auto_adjust=True,
    )
    if df is None or df.empty:
        return None
    if isinstance(df.columns, pd.MultiIndex):
        df.columns = df.columns.get_level_values(0)
    required = {"Open", "High", "Low", "Close", "Volume"}
    if not required.issubset(df.columns):
        return None
    return df


def get_latest_price(symbol: str) -> float | None:
    df = _fetch_ohlcv(symbol, interval="5m", period="1d")
    if df is None or df.empty:
        return None
    return float(df["Close"].iloc[-1])


def evaluate_ultra_signal(symbol: str) -> TradeSignal | None:
    df_1d = _fetch_ohlcv(symbol, interval="1d", period="1y")
    df_4h = _fetch_ohlcv(symbol, interval="1h", period="60d")

    if df_1d is None or df_4h is None:
        return None

    data_1d = add_advanced_indicators(df_1d).dropna()
    data_4h = add_advanced_indicators(df_4h).dropna()

    if len(data_1d) < 20 or len(data_4h) < 20:
        return None

    last_1d = data_1d.iloc[-1]
    last_4h = data_4h.iloc[-1]
    prev_4h = data_4h.iloc[-2]

    price = float(last_4h["Close"])
    atr = float(last_4h["atr"])

    if atr <= 0 or float(last_4h["atr_pct"]) < 0.2:
        return None

    bull_score = 0
    bear_score = 0
    reasons_bull = []
    reasons_bear = []

    if (
        last_1d["Close"] > last_1d["ema_trend"]
        and last_1d["ema_fast"] > last_1d["ema_slow"]
    ):
        bull_score += 2
        reasons_bull.append("1D Trend Bullish")
    elif (
        last_1d["Close"] < last_1d["ema_trend"]
        and last_1d["ema_fast"] < last_1d["ema_slow"]
    ):
        bear_score += 2
        reasons_bear.append("1D Trend Bearish")

    if price > last_4h["vwap"]:
        bull_score += 1
        reasons_bull.append("Above VWAP")
    else:
        bear_score += 1
        reasons_bear.append("Below VWAP")

    rsi = float(last_4h["rsi"])
    if 55 <= rsi <= 70:
        bull_score += 1
        reasons_bull.append(f"RSI Bullish ({rsi:.1f})")
    elif 30 <= rsi <= 45:
        bear_score += 1
        reasons_bear.append(f"RSI Bearish ({rsi:.1f})")

    if last_4h["vol_ratio"] >= 1.4:
        bull_score += 1
        bear_score += 1
        reasons_bull.append(f"Vol Surge ({last_4h['vol_ratio']:.1f}x)")
        reasons_bear.append(f"Vol Surge ({last_4h['vol_ratio']:.1f}x)")

    if (
        prev_4h["is_squeeze"]
        and not last_4h["is_squeeze"]
        and price > last_4h["bb_upper"]
    ):
        bull_score += 2
        reasons_bull.append("Squeeze Breakout UP")
    elif (
        prev_4h["is_squeeze"]
        and not last_4h["is_squeeze"]
        and price < last_4h["bb_lower"]
    ):
        bear_score += 2
        reasons_bear.append("Squeeze Breakout DOWN")

    if price > prev_4h["swing_high"]:
        bull_score += 1
        reasons_bull.append("BOS Bullish")
    elif price < prev_4h["swing_low"]:
        bear_score += 1
        reasons_bear.append("BOS Bearish")

    max_possible = 8
    sl_dist = 1.5 * atr
    tp_dist = 3.0 * atr
    rr = tp_dist / sl_dist

    if bull_score >= 6 and bull_score > bear_score:
        return TradeSignal(
            symbol=symbol,
            side="BUY",
            score=bull_score,
            max_score=max_possible,
            price=price,
            stop_loss=price - sl_dist,
            target=price + tp_dist,
            rr_ratio=rr,
            reason=" + ".join(reasons_bull),
        )

    if bear_score >= 6 and bear_score > bull_score:
        return TradeSignal(
            symbol=symbol,
            side="SELL",
            score=bear_score,
            max_score=max_possible,
            price=price,
            stop_loss=price + sl_dist,
            target=price - tp_dist,
            rr_ratio=rr,
            reason=" + ".join(reasons_bear),
        )

    return None
