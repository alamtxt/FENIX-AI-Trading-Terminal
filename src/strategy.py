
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


# =========================================================
# SYMBOL NORMALIZATION
# =========================================================

def _normalize_nse_symbol(symbol):
    clean = str(symbol).strip().upper()

    if not clean:
        raise ValueError("Empty stock symbol")

    if clean.endswith(".NS") or clean.endswith("-EQ"):
        return clean

    return clean + ".NS"


def _to_yfinance_symbol(symbol):
    clean = str(symbol).strip().upper()

    if clean.endswith("-EQ"):
        clean = clean[:-3]

    if clean.endswith(".NS"):
        return clean

    if not clean:
        raise ValueError("Empty Yahoo Finance symbol")

    return clean + ".NS"


# =========================================================
# OHLCV NORMALIZATION
# =========================================================

def normalize_ohlcv(df):
    if df is None or df.empty:
        return None

    data = df.copy()

    if isinstance(data.columns, pd.MultiIndex):
        data.columns = data.columns.get_level_values(0)

    rename_map = {
        "open": "Open",
        "high": "High",
        "low": "Low",
        "close": "Close",
        "volume": "Volume",
    }

    data.rename(columns=rename_map, inplace=True)

    required = ["Open", "High", "Low", "Close", "Volume"]

    if not set(required).issubset(data.columns):
        return None

    for col in required:
        data[col] = pd.to_numeric(data[col], errors="coerce")

    data = data.dropna(subset=required)

    if data.empty:
        return None

    data = data[
        (data["High"] >= data["Low"])
        & (data["High"] >= data["Open"])
        & (data["High"] >= data["Close"])
        & (data["Low"] <= data["Open"])
        & (data["Low"] <= data["Close"])
    ]

    data = data[data["Close"] > 0]
    data = data.sort_index()
    data = data[~data.index.duplicated(keep="last")]

    return data if not data.empty else None


# =========================================================
# YAHOO FINANCE
# =========================================================

def _fetch_yfinance_ohlcv(symbol, interval, period):
    yahoo_symbol = _to_yfinance_symbol(symbol)

    try:
        logger.info(
            "Yahoo request: %s | %s | %s",
            yahoo_symbol,
            interval,
            period,
        )

        df = yf.download(
            yahoo_symbol,
            interval=interval,
            period=period,
            progress=False,
            auto_adjust=True,
            threads=False,
            timeout=20,
        )

        normalized = normalize_ohlcv(df)

        if normalized is None:
            logger.warning("Yahoo returned no usable data: %s", yahoo_symbol)
            return None

        logger.info(
            "Yahoo data received: %s rows=%d",
            yahoo_symbol,
            len(normalized),
        )

        return normalized

    except Exception:
        logger.exception("Yahoo fetch failed: %s", yahoo_symbol)
        return None


# =========================================================
# SMARTAPI + YAHOO FALLBACK
# =========================================================

def _fetch_ohlcv(symbol, interval, period, lookback_days):
    smart_symbol = _normalize_nse_symbol(symbol)

    try:
        smart_df = fetch_smartapi_ohlcv(
            smart_symbol,
            interval=interval,
            lookback_days=lookback_days,
        )

        smart_df = normalize_ohlcv(smart_df)

        if smart_df is not None:
            logger.info(
                "SmartAPI data received: %s %s rows=%d",
                smart_symbol,
                interval,
                len(smart_df),
            )
            return smart_df

    except Exception:
        logger.exception(
            "SmartAPI fetch failed: %s %s",
            smart_symbol,
            interval,
        )

    # Yahoo has no native 20m interval.
    # Do not mislabel another interval as 20m.
    if interval == "20m":
        logger.warning(
            "20m data unavailable; skipping: %s",
            smart_symbol,
        )
        return None

    return _fetch_yfinance_ohlcv(
        smart_symbol,
        interval,
        period,
    )


# =========================================================
# LATEST PRICE
# =========================================================

def get_latest_price_and_range(symbol):
    df = _fetch_ohlcv(
        symbol=symbol,
        interval="5m",
        period="1d",
        lookback_days=2,
    )

    if df is None or len(df) < 2:
        return None

    candle = df.iloc[-2]

    return (
        float(candle["Close"]),
        float(candle["High"]),
        float(candle["Low"]),
    )


# =========================================================
# DAILY TREND
# =========================================================

def _get_daily_bias(df_1d):
    data = normalize_ohlcv(df_1d)

    if data is None:
        return None

    try:
        data = add_advanced_indicators(data)
    except Exception:
        logger.exception("Daily indicator calculation failed")
        return None

    required = ["ema_21", "ema_50", "ema_200"]

    if not set(required).issubset(data.columns):
        return None

    data = data.dropna(subset=required)

    if len(data) < 2:
        return None

    last = data.iloc[-2]

    if (
        last["Close"] > last["ema_200"]
        and last["ema_50"] > last["ema_200"]
        and last["ema_21"] > last["ema_50"]
    ):
        return "BULL"

    if (
        last["Close"] < last["ema_200"]
        and last["ema_50"] < last["ema_200"]
        and last["ema_21"] < last["ema_50"]
    ):
        return "BEAR"

    return "NEUTRAL"


# =========================================================
# INDICATORS
# =========================================================

def _prepare_indicators(df):
    data = normalize_ohlcv(df)

    if data is None:
        return None

    try:
        data = add_advanced_indicators(data)
    except Exception:
        logger.exception("Indicator calculation failed")
        return None

    required = [
        "ema_9",
        "ema_21",
        "ema_50",
        "rsi",
        "adx",
        "atr",
        "macd",
        "macd_signal",
        "macd_hist",
        "vwap",
        "vol_ratio",
    ]

    if not set(required).issubset(data.columns):
        logger.error(
            "Missing indicator columns: %s",
            set(required) - set(data.columns),
        )
        return None

    data = data.dropna(subset=required)

    if len(data) < 3:
        return None

    return data


# =========================================================
# SINGLE TIMEFRAME EVALUATION
# =========================================================

def evaluate_timeframe_signal(symbol, timeframe, daily_bias=None):
    config = TIMEFRAME_CONFIGS.get(timeframe)

    if config is None:
        return None

    df = _fetch_ohlcv(
        symbol,
        timeframe,
        config["period"],
        config["lookback_days"],
    )

    if df is None or len(df) < config["min_bars"]:
        return None

    data = _prepare_indicators(df)

    if data is None or len(data) < 3:
        return None

    # Last completed candle only.
    last = data.iloc[-2]

    close = float(last["Close"])
    atr = float(last["atr"])
    rsi = float(last["rsi"])
    adx = float(last["adx"])
    volume_ratio = float(last["vol_ratio"])

    if close <= 0 or atr <= 0:
        return None

    atr_pct = atr / close * 100

    if atr_pct < config["min_atr_pct"]:
        return None

    if volume_ratio < config["min_vol_ratio"]:
        return None

    if adx < config["min_adx"]:
        return None

    bullish_score = 0
    bearish_score = 0

    bullish_reasons = []
    bearish_reasons = []

    # EMA trend
    if last["ema_9"] > last["ema_21"]:
        bullish_score += 1
        bullish_reasons.append("EMA 9 above EMA 21")

    elif last["ema_9"] < last["ema_21"]:
        bearish_score += 1
        bearish_reasons.append("EMA 9 below EMA 21")

    if last["ema_21"] > last["ema_50"]:
        bullish_score += 1
        bullish_reasons.append("EMA 21 above EMA 50")

    elif last["ema_21"] < last["ema_50"]:
        bearish_score += 1
        bearish_reasons.append("EMA 21 below EMA 50")

    # RSI
    if 52 <= rsi <= 70:
        bullish_score += 1
        bullish_reasons.append("RSI bullish zone")

    elif 30 <= rsi <= 48:
        bearish_score += 1
        bearish_reasons.append("RSI bearish zone")

    # MACD
    if last["macd"] > last["macd_signal"] and last["macd_hist"] > 0:
        bullish_score += 1
        bullish_reasons.append("MACD bullish")

    elif last["macd"] < last["macd_signal"] and last["macd_hist"] < 0:
        bearish_score += 1
        bearish_reasons.append("MACD bearish")

    # VWAP
    if close > last["vwap"]:
        bullish_score += 1
        bullish_reasons.append("Price above VWAP")

    elif close < last["vwap"]:
        bearish_score += 1
        bearish_reasons.append("Price below VWAP")

    # Candle direction
    if close > float(last["Open"]):
        bullish_score += 1
        bullish_reasons.append("Bullish candle")

    elif close < float(last["Open"]):
        bearish_score += 1
        bearish_reasons.append("Bearish candle")

    # ADX strength
    if adx >= 25:
        if bullish_score > bearish_score:
            bullish_score += 1
            bullish_reasons.append("Strong trend ADX")

        elif bearish_score > bullish_score:
            bearish_score += 1
            bearish_reasons.append("Strong trend ADX")

    # Volume
    if volume_ratio >= 1.5:
        if bullish_score > bearish_score:
            bullish_score += 1
            bullish_reasons.append("High volume")

        elif bearish_score > bullish_score:
            bearish_score += 1
            bearish_reasons.append("High volume")

    # Daily bias
    if daily_bias == "BULL":
        bullish_score += 1
        bullish_reasons.append("Daily bullish bias")

    elif daily_bias == "BEAR":
        bearish_score += 1
        bearish_reasons.append("Daily bearish bias")

    max_score = 9

    if bullish_score >= 6 and bullish_score > bearish_score:
        side = "BUY"
        score = bullish_score
        reasons = bullish_reasons

    elif bearish_score >= 6 and bearish_score > bullish_score:
        side = "SELL"
        score = bearish_score
        reasons = bearish_reasons

    else:
        return None

    sl_distance = atr * config["sl_mult"]
    tp_distance = atr * config["tp_mult"]

    if side == "BUY":
        stop_loss = close - sl_distance
        target = close + tp_distance
    else:
        stop_loss = close + sl_distance
        target = close - tp_distance

    if stop_loss <= 0 or target <= 0:
        return None

    return TradeSignal(
        symbol=_normalize_nse_symbol(symbol),
        timeframe=timeframe,
        side=side,
        score=score,
        max_score=max_score,
        price=close,
        stop_loss=stop_loss,
        target=target,
        rr_ratio=tp_distance / sl_distance,
        reason="; ".join(reasons),
    )


# =========================================================
# MULTI TIMEFRAME SCANNER
# =========================================================

def evaluate_multi_tf_signals(symbol, timeframes=None):
    if timeframes is None:
        timeframes = ["5m", "20m", "1h"]

    signals = []
    daily_bias = None

    try:
        daily_df = _fetch_ohlcv(
            symbol,
            interval="1d",
            period="1y",
            lookback_days=365,
        )

        if daily_df is not None:
            daily_bias = _get_daily_bias(daily_df)

    except Exception:
        logger.exception(
            "Daily trend unavailable: %s",
            symbol,
        )

    for timeframe in timeframes:
        try:
            signal = evaluate_timeframe_signal(
                symbol=symbol,
                timeframe=timeframe,
                daily_bias=daily_bias,
            )

            if signal is not None:
                signals.append(signal)

        except Exception:
            logger.exception(
                "Timeframe evaluation failed: %s %s",
                symbol,
                timeframe,
            )

    return signals
