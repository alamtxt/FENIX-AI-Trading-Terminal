
from dataclasses import dataclass
import logging

import pandas as pd
import yfinance as yf

from src.indicators import add_advanced_indicators
from src.smartapi_feed import fetch_smartapi_ohlcv


logger = logging.getLogger(__name__)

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
        "period": "7d",
        "lookback_days": 7,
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


# =========================================================
# DATA NORMALIZATION
# =========================================================

def normalize_ohlcv(df):
    if df is None or not isinstance(df, pd.DataFrame):
        return None

    if df.empty:
        return None

    data = df.copy()

    if isinstance(data.columns, pd.MultiIndex):
        first_level = list(data.columns.get_level_values(0))
        second_level = list(data.columns.get_level_values(1))

        required_names = {"Open", "High", "Low", "Close", "Volume"}

        if required_names.issubset(set(first_level)):
            data.columns = data.columns.get_level_values(0)
        elif required_names.issubset(set(second_level)):
            data.columns = data.columns.get_level_values(1)
        else:
            data.columns = data.columns.get_level_values(0)

    rename_map = {
        str(column).strip().lower(): str(column).strip().title()
        for column in data.columns
    }

    data.rename(columns=rename_map, inplace=True)

    required = ["Open", "High", "Low", "Close", "Volume"]

    if not set(required).issubset(data.columns):
        logger.warning(
            "OHLCV columns missing: %s",
            set(required) - set(data.columns)
        )
        return None

    for column in required:
        data[column] = pd.to_numeric(
            data[column],
            errors="coerce"
        )

    data = data.dropna(subset=required)

    if data.empty:
        return None

    data = data[
        (data["Close"] > 0)
        & (data["High"] >= data["Low"])
        & (data["High"] >= data["Open"])
        & (data["High"] >= data["Close"])
        & (data["Low"] <= data["Open"])
        & (data["Low"] <= data["Close"])
        & (data["Volume"] >= 0)
    ]

    data = data.sort_index()
    data = data[~data.index.duplicated(keep="last")]

    return data if not data.empty else None


# =========================================================
# YAHOO FINANCE DATA
# =========================================================

def _fetch_yfinance_ohlcv(symbol, interval, period):
    try:
        logger.info(
            "Yahoo Finance request: %s | %s | %s",
            symbol, interval, period
        )

        df = yf.download(
            tickers=symbol,
            interval=interval,
            period=period,
            progress=False,
            auto_adjust=True,
            threads=False,
            group_by="column",
        )

        data = normalize_ohlcv(df)

        if data is None:
            logger.warning(
                "Yahoo returned no usable OHLCV data: %s %s",
                symbol, interval
            )
            return None

        logger.info(
            "Yahoo data received: %s | %s | candles=%d",
            symbol, interval, len(data)
        )

        return data

    except Exception:
        logger.exception(
            "Yahoo Finance fetch failed: %s %s",
            symbol, interval
        )
        return None


# =========================================================
# 20-MINUTE CANDLE BUILDER
# =========================================================

def _resample_20m(df):
    data = normalize_ohlcv(df)

    if data is None or data.empty:
        return None

    try:
        if not isinstance(data.index, pd.DatetimeIndex):
            logger.warning("Cannot resample: datetime index missing")
            return None

        if data.index.tz is None:
            data.index = data.index.tz_localize("Asia/Kolkata")
        else:
            data.index = data.index.tz_convert("Asia/Kolkata")

        # NSE session alignment: 09:15, 09:35, 09:55...
        rule = {
            "Open": "first",
            "High": "max",
            "Low": "min",
            "Close": "last",
            "Volume": "sum",
        }

        candles = data.resample(
            "20min",
            origin="start_day",
            offset="15min",
            label="left",
            closed="left",
        ).agg(rule)

        counts = data["Close"].resample(
            "20min",
            origin="start_day",
            offset="15min",
            label="left",
            closed="left",
        ).count()

        # Four complete 5-minute candles are required.
        candles = candles[counts == 4]
        candles = candles.dropna()

        if candles.empty:
            logger.warning("No complete 20m candles available")
            return None

        logger.info(
            "20m candles created from 5m data: %d",
            len(candles)
        )

        return normalize_ohlcv(candles)

    except Exception:
        logger.exception("20m resampling failed")
        return None


# =========================================================
# SMARTAPI + YAHOO FALLBACK
# =========================================================

def _fetch_ohlcv(symbol, interval, period, lookback_days):
    symbol = str(symbol).strip().upper()

    # First preference: Angel One SmartAPI.
    try:
        smart_df = fetch_smartapi_ohlcv(
            symbol,
            interval=interval,
            lookback_days=lookback_days
        )

        smart_data = normalize_ohlcv(smart_df)

        if smart_data is not None and not smart_data.empty:
            logger.info(
                "DATA SOURCE=SMARTAPI | %s | %s",
                symbol, interval
            )
            return smart_data

    except Exception:
        logger.exception(
            "SmartAPI fetch failed: %s %s",
            symbol, interval
        )

    # 20m fallback: fetch real 5m candles and resample.
    if interval == "20m":
        five_minute_data = _fetch_yfinance_ohlcv(
            symbol=symbol,
            interval="5m",
            period="7d"
        )

        if five_minute_data is None:
            logger.warning(
                "20m unavailable: no SmartAPI or Yahoo 5m data for %s",
                symbol
            )
            return None

        result = _resample_20m(five_minute_data)

        if result is not None:
            logger.info(
                "DATA SOURCE=YAHOO_5M_RESAMPLED | %s | 20m",
                symbol
            )

        return result

    # Other supported intervals: Yahoo fallback.
    yahoo_data = _fetch_yfinance_ohlcv(
        symbol=symbol,
        interval=interval,
        period=period
    )

    if yahoo_data is not None:
        logger.info(
            "DATA SOURCE=YAHOO_FINANCE | %s | %s",
            symbol, interval
        )

    return yahoo_data


# =========================================================
# COMPLETED CANDLE SELECTION
# =========================================================

def _last_completed_position(df, timeframe):
    if df is None or df.empty:
        return None

    if not isinstance(df.index, pd.DatetimeIndex):
        return -2 if len(df) >= 2 else None

    durations = {
        "5m": pd.Timedelta(minutes=5),
        "20m": pd.Timedelta(minutes=20),
        "1h": pd.Timedelta(hours=1),
        "1d": pd.Timedelta(days=1),
    }

    duration = durations.get(timeframe)

    if duration is None:
        return -2 if len(df) >= 2 else None

    try:
        last_timestamp = df.index[-1]

        if last_timestamp.tzinfo is None:
            last_timestamp = last_timestamp.tz_localize(
                "Asia/Kolkata"
            )
        else:
            last_timestamp = last_timestamp.tz_convert(
                "Asia/Kolkata"
            )

        now = pd.Timestamp.now(tz="Asia/Kolkata")
        candle_end = last_timestamp + duration

        if candle_end <= now:
            return len(df) - 1

        if len(df) >= 2:
            return len(df) - 2

        return None

    except Exception:
        logger.exception("Completed candle selection failed")
        return -2 if len(df) >= 2 else None


# =========================================================
# LATEST PRICE
# =========================================================

def get_latest_price_and_range(symbol):
    df = _fetch_ohlcv(
        symbol=symbol,
        interval="5m",
        period="1d",
        lookback_days=2
    )

    if df is None or len(df) < 2:
        return None

    position = _last_completed_position(df, "5m")

    if position is None:
        return None

    candle = df.iloc[position]

    return (
        float(candle["Close"]),
        float(candle["High"]),
        float(candle["Low"])
    )


# =========================================================
# DAILY TREND BIAS
# =========================================================

def _get_daily_bias(df_1d):
    data = normalize_ohlcv(df_1d)

    if data is None or len(data) < 200:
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

    position = _last_completed_position(data, "1d")

    if position is None:
        return None

    last = data.iloc[position]

    bullish = (
        last["Close"] > last["ema_200"]
        and last["ema_50"] > last["ema_200"]
        and last["ema_21"] > last["ema_50"]
    )

    bearish = (
        last["Close"] < last["ema_200"]
        and last["ema_50"] < last["ema_200"]
        and last["ema_21"] < last["ema_50"]
    )

    if bullish:
        return "BULL"

    if bearish:
        return "BEAR"

    return "NEUTRAL"


# =========================================================
# INDICATOR PREPARATION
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

    missing = set(required) - set(data.columns)

    if missing:
        logger.error("Missing indicator columns: %s", missing)
        return None

    data = data.replace(
        [float("inf"), float("-inf")],
        float("nan")
    )

    data = data.dropna(subset=required)

    if len(data) < 2:
        return None

    return data


# =========================================================
# SINGLE TIMEFRAME SIGNAL
# =========================================================

def evaluate_timeframe_signal(symbol, timeframe, daily_bias=None):
    config = TIMEFRAME_CONFIGS.get(timeframe)

    if config is None:
        logger.warning("Unsupported timeframe: %s", timeframe)
        return None

    df = _fetch_ohlcv(
        symbol=symbol,
        interval=timeframe,
        period=config["period"],
        lookback_days=config["lookback_days"]
    )

    if df is None or len(df) < config["min_bars"]:
        logger.info(
            "Insufficient data: %s | %s | bars=%s",
            symbol,
            timeframe,
            0 if df is None else len(df)
        )
        return None

    data = _prepare_indicators(df)

    if data is None or len(data) < 2:
        logger.info(
            "Indicators unavailable: %s | %s",
            symbol, timeframe
        )
        return None

    position = _last_completed_position(data, timeframe)

    if position is None or position < 0:
        return None

    last = data.iloc[position]

    close = float(last["Close"])
    atr = float(last["atr"])
    rsi = float(last["rsi"])
    adx = float(last["adx"])
    volume_ratio = float(last["vol_ratio"])

    if not all(map(
        lambda value: pd.notna(value) and value > 0,
        [close, atr]
    )):
        return None

    atr_pct = (atr / close) * 100

    # Quality filters are intentionally retained.
    if atr_pct < config["min_atr_pct"]:
        return None

    if pd.isna(volume_ratio) or volume_ratio < config["min_vol_ratio"]:
        return None

    if pd.isna(adx) or adx < config["min_adx"]:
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
    if (
        last["macd"] > last["macd_signal"]
        and last["macd_hist"] > 0
    ):
        bullish_score += 1
        bullish_reasons.append("MACD bullish")
    elif (
        last["macd"] < last["macd_signal"]
        and last["macd_hist"] < 0
    ):
        bearish_score += 1
        bearish_reasons.append("MACD bearish")

    # VWAP proxy
    if close > last["vwap"]:
        bullish_score += 1
        bullish_reasons.append("Price above rolling VWAP")
    elif close < last["vwap"]:
        bearish_score += 1
        bearish_reasons.append("Price below rolling VWAP")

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

    # Volume confirmation
    if volume_ratio >= 1.5:
        if bullish_score > bearish_score:
            bullish_score += 1
            bullish_reasons.append("High volume")
        elif bearish_score > bullish_score:
            bearish_score += 1
            bearish_reasons.append("High volume")

    # Daily trend confirmation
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

    rr_ratio = tp_distance / sl_distance

    signal = TradeSignal(
        symbol=symbol,
        timeframe=timeframe,
        side=side,
        score=score,
        max_score=max_score,
        price=close,
        stop_loss=stop_loss,
        target=target,
        rr_ratio=rr_ratio,
        reason="; ".join(reasons),
    )

    logger.info(
        "PAPER RESEARCH CANDIDATE: %s %s %s score=%d/%d",
        symbol, timeframe, side, score, max_score
    )

    return signal


# =========================================================
# MULTI-TIMEFRAME SCANNER
# =========================================================

def evaluate_multi_tf_signals(symbol, timeframes=None):
    if timeframes is None:
        timeframes = ["5m", "20m", "1h"]

    signals = []

    # Daily bias is optional context, not a hard dependency.
    daily_bias = None

    try:
        daily_df = _fetch_ohlcv(
            symbol=symbol,
            interval="1d",
            period="1y",
            lookback_days=365
        )

        if daily_df is not None:
            daily_bias = _get_daily_bias(daily_df)

    except Exception:
        logger.exception(
            "Daily bias unavailable: %s",
            symbol
        )

    for timeframe in timeframes:
        try:
            signal = evaluate_timeframe_signal(
                symbol=symbol,
                timeframe=timeframe,
                daily_bias=daily_bias
            )

            if signal is not None:
                signals.append(signal)

        except Exception:
            logger.exception(
                "Timeframe evaluation failed: %s | %s",
                symbol, timeframe
            )

    logger.info(
        "SCAN RESULT: %s | timeframes=%s | signals=%d",
        symbol, ",".join(timeframes), len(signals)
    )

    return signals
