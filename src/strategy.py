from dataclasses import dataclass
import logging
import pandas as pd
import yfinance as yf
from src.indicators import add_advanced_indicators
from src.smartapi_feed import fetch_smartapi_ohlcv

logger = logging.getLogger(__name__)


@dataclass
class TradeSignal:
    symbol: str
    timeframe: str
    side: str
    score: int
    max_score: int
    price: float
    stop_loss: float
    target: float
    rr_ratio: float
    reason: str


TIMEFRAME_CONFIGS = {
    "5m": {
        "period": "7d",
        "lookback_days": 7,
        "min_bars": 50,
        "min_atr_pct": 0.12,
        "min_vol_ratio": 1.10,
        "min_adx": 18.0,
        "sl_mult": 1.2,
        "tp_mult": 2.4,
    },
    "20m": {
        "period": "30d",
        "lookback_days": 30,
        "min_bars": 50,
        "min_atr_pct": 0.16,
        "min_vol_ratio": 1.05,
        "min_adx": 20.0,
        "sl_mult": 1.3,
        "tp_mult": 2.6,
    },
    "1h": {
        "period": "60d",
        "lookback_days": 60,
        "min_bars": 50,
        "min_atr_pct": 0.20,
        "min_vol_ratio": 1.00,
        "min_adx": 20.0,
        "sl_mult": 1.3,
        "tp_mult": 2.6,
    },
}


def _fetch_yfinance_ohlcv(symbol: str, interval: str, period: str) -> pd.DataFrame | None:
    try:
        df = yf.download(
            symbol,
            interval=interval,
            period=period,
            progress=False,
            auto_adjust=True,
            threads=False,
        )
        if df is None or df.empty:
            return None
        if isinstance(df.columns, pd.MultiIndex):
            df.columns = df.columns.get_level_values(0)
        required = {"Open", "High", "Low", "Close", "Volume"}
        if not required.issubset(set(df.columns)):
            return None
        return df
    except Exception as e:
        logger.warning("yfinance failed %s (%s %s): %s", symbol, interval, period, e)
        return None


def _fetch_ohlcv(symbol: str, interval: str, period: str, lookback_days: int) -> pd.DataFrame | None:
    """Tries Angel One SmartAPI first for NSE stocks, then falls back to yfinance."""
    df_smart = fetch_smartapi_ohlcv(symbol, interval=interval, lookback_days=lookback_days)
    if df_smart is not None and not df_smart.empty:
        return df_smart

    yf_interval = "15m" if interval == "20m" else interval
    return _fetch_yfinance_ohlcv(symbol, interval=yf_interval, period=period)


def get_latest_price_and_range(symbol: str) -> tuple[float, float, float] | None:
    """Returns (LTP, High, Low) from latest 5m candle using SmartAPI first."""
    df = _fetch_ohlcv(symbol, interval="5m", period="1d", lookback_days=2)
    if df is None or df.empty:
        return None
    latest = df.iloc[-1]
    return float(latest["Close"]), float(latest["High"]), float(latest["Low"])


def _get_daily_bias(df_1d: pd.DataFrame) -> str | None:
    data_1d = add_advanced_indicators(df_1d).dropna()
    if len(data_1d) < 50:
        return None
    last_1d = data_1d.iloc[-1]

    daily_bull = (
        last_1d["Close"] > last_1d["ema_200"]
        and last_1d["ema_50"] > last_1d["ema_200"]
        and last_1d["ema_21"] > last_1d["ema_50"]
    )
    daily_bear = (
        last_1d["Close"] < last_1d["ema_200"]
        and last_1d["ema_50"] < last_1d["ema_200"]
        and last_1d["ema_21"] < last_1d["ema_50"]
    )

    if daily_bull:
        return "BULL"
    if daily_bear:
        return "BEAR"
    return None


def evaluate_timeframe_signal(
    symbol: str,
    timeframe: str,
    daily_bias: str,
) -> TradeSignal | None:
    """
    Evaluates a specific timeframe (5m, 20m, or 1h) using closed candle iloc[-2]
    aligned with the Daily trend bias.
    """
    cfg = TIMEFRAME_CONFIGS.get(timeframe)
    if not cfg:
        logger.warning("Unsupported timeframe: %s", timeframe)
        return None

    MIN_SCORE = 8
    MAX_SCORE = 14

    df_tf = _fetch_ohlcv(
        symbol,
        interval=timeframe,
        period=cfg["period"],
        lookback_days=cfg["lookback_days"],
    )
    if df_tf is None:
        return None

    data_tf = add_advanced_indicators(df_tf).dropna()
    if len(data_tf) < cfg["min_bars"]:
        return None

    last_bar = data_tf.iloc[-2]
    prev_bar = data_tf.iloc[-3]

    price = float(last_bar["Close"])
    atr = float(last_bar["atr"])
    atr_pct = float(last_bar["atr_pct"])
    vol_r = float(last_bar["vol_ratio"])
    rsi = float(last_bar["rsi"])
    adx = float(last_bar["adx"]) if not pd.isna(last_bar["adx"]) else 0.0

    if atr <= 0 or atr_pct < cfg["min_atr_pct"]:
        return None
    if vol_r < cfg["min_vol_ratio"]:
        return None
    if adx < cfg["min_adx"]:
        return None

    tf_bull = (
        last_bar["ema_9"] > last_bar["ema_21"]
        and last_bar["ema_21"] > last_bar["ema_50"]
        and price > last_bar["ema_21"]
    )
    tf_bear = (
        last_bar["ema_9"] < last_bar["ema_21"]
        and last_bar["ema_21"] < last_bar["ema_50"]
        and price < last_bar["ema_21"]
    )

    if daily_bias == "BULL" and not tf_bull:
        return None
    if daily_bias == "BEAR" and not tf_bear:
        return None

    bull = 0
    bear = 0
    reasons_bull: list[str] = []
    reasons_bear: list[str] = []

    if daily_bias == "BULL":
        bull += 3
        reasons_bull.append("Daily Trend UP")
    elif daily_bias == "BEAR":
        bear += 3
        reasons_bear.append("Daily Trend DOWN")

    if tf_bull:
        bull += 2
        reasons_bull.append(f"{timeframe} EMA Stack Bull")
    if tf_bear:
        bear += 2
        reasons_bear.append(f"{timeframe} EMA Stack Bear")

    if daily_bias == "BULL" and 40 <= rsi <= 60:
        bull += 2
        reasons_bull.append(f"RSI ({rsi:.0f})")
    elif daily_bias == "BEAR" and 40 <= rsi <= 60:
        bear += 2
        reasons_bear.append(f"RSI ({rsi:.0f})")

    if vol_r >= 1.8:
        bull += 2
        bear += 2
        reasons_bull.append(f"Strong Vol ({vol_r:.1f}x)")
        reasons_bear.append(f"Strong Vol ({vol_r:.1f}x)")
    elif vol_r >= 1.2:
        bull += 1
        bear += 1
        reasons_bull.append(f"Vol ({vol_r:.1f}x)")
        reasons_bear.append(f"Vol ({vol_r:.1f}x)")

    macd_bull = last_bar["macd_hist"] > 0 and last_bar["macd"] > last_bar["macd_signal"]
    macd_bear = last_bar["macd_hist"] < 0 and last_bar["macd"] < last_bar["macd_signal"]
    if macd_bull:
        bull += 2
        reasons_bull.append("MACD Bullish")
    if macd_bear:
        bear += 2
        reasons_bear.append("MACD Bearish")

    if price > last_bar["vwap"]:
        bull += 1
        reasons_bull.append("Above VWAP")
    else:
        bear += 1
        reasons_bear.append("Below VWAP")

    if adx >= 25:
        if daily_bias == "BULL":
            bull += 1
            reasons_bull.append(f"ADX ({adx:.0f})")
        if daily_bias == "BEAR":
            bear += 1
            reasons_bear.append(f"ADX ({adx:.0f})")

    if price > prev_bar["swing_high"] and daily_bias == "BULL":
        bull += 1
        reasons_bull.append("BOS Up")
    if price < prev_bar["swing_low"] and daily_bias == "BEAR":
        bear += 1
        reasons_bear.append("BOS Down")

    sl_mult = cfg["sl_mult"]
    tp_mult = cfg["tp_mult"]

    if daily_bias == "BULL" and bull >= MIN_SCORE and bull >= bear + 2:
        side = "BUY"
        score = bull
        reasons = reasons_bull
        sl = price - (sl_mult * atr)
        tp = price + (tp_mult * atr)
    elif daily_bias == "BEAR" and bear >= MIN_SCORE and bear >= bull + 2:
        side = "SELL"
        score = bear
        reasons = reasons_bear
        sl = price + (sl_mult * atr)
        tp = price - (tp_mult * atr)
    else:
        return None

    rr = abs(tp - price) / max(abs(price - sl), 1e-9)

    return TradeSignal(
        symbol=symbol,
        timeframe=timeframe,
        side=side,
        score=score,
        max_score=MAX_SCORE,
        price=round(price, 2),
        stop_loss=round(sl, 2),
        target=round(tp, 2),
        rr_ratio=round(rr, 2),
        reason=" + ".join(reasons),
    )


def evaluate_multi_tf_signals(symbol: str, timeframes: list[str] | None = None) -> list[TradeSignal]:
    """Fetches Daily bias once and evaluates 5m, 20m, and 1h signals."""
    tfs = timeframes or ["5m", "20m", "1h"]
    df_1d = _fetch_ohlcv(symbol, interval="1d", period="1y", lookback_days=365)
    if df_1d is None:
        logger.info("%s: daily data fetch failed", symbol)
        return []

    daily_bias = _get_daily_bias(df_1d)
    if not daily_bias:
        logger.info("%s: no strong daily trend — skip", symbol)
        return []

    signals: list[TradeSignal] = []
    for tf in tfs:
        try:
            sig = evaluate_timeframe_signal(symbol, tf, daily_bias)
            if sig:
                signals.append(sig)
        except Exception as e:
            logger.exception("Error evaluating %s on %s: %s", symbol, tf, e)
    return signals
