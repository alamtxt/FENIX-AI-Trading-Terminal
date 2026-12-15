from dataclasses import dataclass
import logging

import pandas as pd
import yfinance as yf

from src.indicators import add_advanced_indicators
from src.smartapi_feed import fetch_smartapi_ohlcv

logger = logging.getLogger(__name__)

TIMEFRAME_CONFIGS = {
    "5m": {
        "period": "7d", "lookback_days": 7, "min_bars": 50,
        "min_atr_pct": 0.12, "min_vol_ratio": 1.10,
        "min_adx": 18.0, "sl_mult": 1.2, "tp_mult": 2.4,
    },
    "20m": {
        "period": "7d", "lookback_days": 7, "min_bars": 50,
        "min_atr_pct": 0.16, "min_vol_ratio": 1.05,
        "min_adx": 20.0, "sl_mult": 1.3, "tp_mult": 2.6,
    },
    "1h": {
        "period": "60d", "lookback_days": 60, "min_bars": 50,
        "min_atr_pct": 0.20, "min_vol_ratio": 1.00,
        "min_adx": 20.0, "sl_mult": 1.3, "tp_mult": 2.6,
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


def _diag(diagnostics, status, reason):
    if diagnostics is not None:
        diagnostics["status"] = status
        diagnostics["reason"] = str(reason)[:300]


def normalize_ohlcv(df):
    if df is None or not isinstance(df, pd.DataFrame) or df.empty:
        return None

    data = df.copy()
    required = {"Open", "High", "Low", "Close", "Volume"}

    if isinstance(data.columns, pd.MultiIndex):
        first = set(data.columns.get_level_values(0))
        second = set(data.columns.get_level_values(1))

        if required.issubset(first):
            data.columns = data.columns.get_level_values(0)
        elif required.issubset(second):
            data.columns = data.columns.get_level_values(1)
        else:
            data.columns = data.columns.get_level_values(0)

    rename = {
        str(c).strip().lower(): str(c).strip().title()
        for c in data.columns
    }
    data.rename(columns=rename, inplace=True)

    if not required.issubset(data.columns):
        logger.warning(
            "OHLCV columns missing: %s",
            required - set(data.columns)
        )
        return None

    for col in required:
        data[col] = pd.to_numeric(data[col], errors="coerce")

    data = data.dropna(subset=list(required))

    if data.empty:
        return None

    valid = (
        (data["Close"] > 0)
        & (data["High"] >= data["Low"])
        & (data["High"] >= data["Open"])
        & (data["High"] >= data["Close"])
        & (data["Low"] <= data["Open"])
        & (data["Low"] <= data["Close"])
        & (data["Volume"] >= 0)
    )

    data = data.loc[valid].sort_index()
    data = data[~data.index.duplicated(keep="last")]

    return data if not data.empty else None


def _fetch_yfinance_ohlcv(symbol, interval, period):
    try:
        logger.info(
            "Yahoo Finance request: %s | %s | %s",
            symbol, interval, period
        )

        raw = yf.download(
            tickers=symbol,
            interval=interval,
            period=period,
            progress=False,
            auto_adjust=True,
            threads=False,
            group_by="column",
        )

        data = normalize_ohlcv(raw)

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


def _resample_20m(df):
    data = normalize_ohlcv(df)

    if data is None or data.empty:
        return None

    try:
        if not isinstance(data.index, pd.DatetimeIndex):
            logger.warning(
                "Cannot resample 20m: datetime index missing"
            )
            return None

        if data.index.tz is None:
            data.index = data.index.tz_localize("Asia/Kolkata")
        else:
            data.index = data.index.tz_convert("Asia/Kolkata")

        rule = {
            "Open": "first",
            "High": "max",
            "Low": "min",
            "Close": "last",
            "Volume": "sum",
        }

        kwargs = {
            "rule": "20min",
            "origin": "start_day",
            "offset": "15min",
            "label": "left",
            "closed": "left",
        }

        candles = data.resample(**kwargs).agg(rule)
        counts = data["Close"].resample(**kwargs).count()

        candles = candles[counts == 4].dropna()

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


def _fetch_ohlcv(symbol, interval, period, lookback_days):
    symbol = str(symbol).strip().upper()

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

    if interval == "20m":
        five_minute_data = _fetch_yfinance_ohlcv(
            symbol, "5m", "7d"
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

    yahoo_data = _fetch_yfinance_ohlcv(
        symbol, interval, period
    )

    if yahoo_data is not None:
        logger.info(
            "DATA SOURCE=YAHOO_FINANCE | %s | %s",
            symbol, interval
        )

    return yahoo_data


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
        stamp = df.index[-1]

        if stamp.tzinfo is None:
            stamp = stamp.tz_localize("Asia/Kolkata")
        else:
            stamp = stamp.tz_convert("Asia/Kolkata")

        now = pd.Timestamp.now(tz="Asia/Kolkata")

        if stamp + duration <= now:
            return len(df) - 1

        return len(df) - 2 if len(df) >= 2 else None

    except Exception:
        logger.exception("Completed candle selection failed")
        return -2 if len(df) >= 2 else None


def get_latest_price_and_range(symbol):
    df = _fetch_ohlcv(symbol, "5m", "1d", 2)

    if df is None or len(df) < 2:
        return None

    pos = _last_completed_position(df, "5m")

    if pos is None:
        return None

    candle = df.iloc[pos]

    return (
        float(candle["Close"]),
        float(candle["High"]),
        float(candle["Low"])
    )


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

    pos = _last_completed_position(data, "1d")

    if pos is None:
        return None

    last = data.iloc[pos]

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

    return data if len(data) >= 2 else None


def evaluate_timeframe_signal(
    symbol, timeframe, daily_bias=None, diagnostics=None
):
    """Evaluate one timeframe and optionally record its result."""

    _diag(diagnostics, "STARTED", "Evaluation started")

    config = TIMEFRAME_CONFIGS.get(timeframe)

    if config is None:
        _diag(diagnostics, "ERROR", "Unsupported timeframe")
        logger.warning("Unsupported timeframe: %s", timeframe)
        return None

    try:
        df = _fetch_ohlcv(
            symbol=symbol,
            interval=timeframe,
            period=config["period"],
            lookback_days=config["lookback_days"],
        )
    except Exception as exc:
        _diag(
            diagnostics,
            "ERROR",
            f"OHLCV fetch exception: {exc}"
        )
        logger.exception(
            "OHLCV fetch exception: %s %s",
            symbol, timeframe
        )
        return None

    if df is None or len(df) == 0:
        _diag(
            diagnostics,
            "DATA_UNAVAILABLE",
            "No usable OHLCV candles from available providers"
        )
        return None

    if len(df) < config["min_bars"]:
        _diag(
            diagnostics,
            "INSUFFICIENT_DATA",
            f"Received {len(df)} candles; minimum required is {config['min_bars']}"
        )
        return None

    data = _prepare_indicators(df)

    if data is None or len(data) < 2:
        _diag(
            diagnostics,
            "INDICATOR_UNAVAILABLE",
            "Indicators failed, required columns missing, or insufficient valid rows"
        )
        return None

    position = _last_completed_position(data, timeframe)

    if position is None or position < 0:
        _diag(
            diagnostics,
            "NO_COMPLETED_CANDLE",
            "No completed candle available"
        )
        return None

    last = data.iloc[position]

    try:
        close = float(last["Close"])
        atr = float(last["atr"])
        rsi = float(last["rsi"])
        adx = float(last["adx"])
        volume_ratio = float(last["vol_ratio"])

    except (TypeError, ValueError, KeyError) as exc:
        _diag(
            diagnostics,
            "INDICATOR_INVALID",
            f"Could not read indicator values: {exc}"
        )
        return None

    if not all(
        pd.notna(value) and value > 0
        for value in [close, atr]
    ):
        _diag(
            diagnostics,
            "INDICATOR_INVALID",
            "Close or ATR is missing/non-positive"
        )
        return None

    atr_pct = (atr / close) * 100

    if atr_pct < config["min_atr_pct"]:
        _diag(
            diagnostics,
            "FILTER_REJECTED",
            f"ATR% {atr_pct:.3f} below minimum {config['min_atr_pct']:.3f}"
        )
        return None

    if pd.isna(volume_ratio) or volume_ratio < config["min_vol_ratio"]:
        _diag(
            diagnostics,
            "FILTER_REJECTED",
            f"Volume ratio {volume_ratio} below minimum {config['min_vol_ratio']}"
        )
        return None

    if pd.isna(adx) or adx < config["min_adx"]:
        _diag(
            diagnostics,
            "FILTER_REJECTED",
            f"ADX {adx} below minimum {config['min_adx']}"
        )
        return None

    bullish_score = 0
    bearish_score = 0

    bullish_reasons = []
    bearish_reasons = []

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

    if 52 <= rsi <= 70:
        bullish_score += 1
        bullish_reasons.append("RSI bullish zone")

    elif 30 <= rsi <= 48:
        bearish_score += 1
        bearish_reasons.append("RSI bearish zone")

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

    if close > last["vwap"]:
        bullish_score += 1
        bullish_reasons.append("Price above rolling VWAP")

    elif close < last["vwap"]:
        bearish_score += 1
        bearish_reasons.append("Price below rolling VWAP")

    if close > float(last["Open"]):
        bullish_score += 1
        bullish_reasons.append("Bullish candle")

    elif close < float(last["Open"]):
        bearish_score += 1
        bearish_reasons.append("Bearish candle")

    if adx >= 25:
        if bullish_score > bearish_score:
            bullish_score += 1
            bullish_reasons.append("Strong trend ADX")

        elif bearish_score > bullish_score:
            bearish_score += 1
            bearish_reasons.append("Strong trend ADX")

    if volume_ratio >= 1.5:
        if bullish_score > bearish_score:
            bullish_score += 1
            bullish_reasons.append("High volume")

        elif bearish_score > bullish_score:
            bearish_score += 1
            bearish_reasons.append("High volume")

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
        _diag(
            diagnostics,
            "NO_SIGNAL",
            f"Score threshold not met: BUY={bullish_score}, SELL={bearish_score}, required >=6"
        )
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
        _diag(
            diagnostics,
            "INVALID_RISK_LEVELS",
            "Calculated stop or target is non-positive"
        )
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

    _diag(
        diagnostics,
        "SIGNAL_GENERATED",
        f"{side}, score {score}/{max_score}"
    )

    logger.info(
        "PAPER RESEARCH CANDIDATE: %s %s %s score=%d/%d",
        symbol, timeframe, side, score, max_score
    )

    return signal


def evaluate_multi_tf_signals(
    symbol, timeframes=None, diagnostics=None
):
    """Return paper-research candidates and optional per-timeframe diagnostics."""

    if timeframes is None:
        timeframes = ["5m", "20m", "1h"]

    signals = []

    if diagnostics is not None:
        diagnostics.clear()
        diagnostics["symbol"] = symbol
        diagnostics["daily_bias"] = {
            "status": "PENDING",
            "reason": ""
        }
        diagnostics["timeframes"] = {}

    daily_bias = None

    try:
        daily_df = _fetch_ohlcv(
            symbol=symbol,
            interval="1d",
            period="1y",
            lookback_days=365
        )

        if daily_df is None or daily_df.empty:
            if diagnostics is not None:
                diagnostics["daily_bias"] = {
                    "status": "DATA_UNAVAILABLE",
                    "reason": "No daily OHLCV data from available providers"
                }

        else:
            daily_bias = _get_daily_bias(daily_df)

            if diagnostics is not None:
                diagnostics["daily_bias"] = {
                    "status": (
                        "AVAILABLE" if daily_bias
                        else "INSUFFICIENT_DATA"
                    ),
                    "reason": str(
                        daily_bias or "Daily trend could not be determined"
                    )
                }

    except Exception as exc:
        logger.exception(
            "Daily bias unavailable: %s",
            symbol
        )

        if diagnostics is not None:
            diagnostics["daily_bias"] = {
                "status": "ERROR",
                "reason": str(exc)[:300]
            }

    for timeframe in timeframes:
        tf_diag = {}

        try:
            signal = evaluate_timeframe_signal(
                symbol=symbol,
                timeframe=timeframe,
                daily_bias=daily_bias,
                diagnostics=tf_diag,
            )

            if signal is not None:
                signals.append(signal)

        except Exception as exc:
            logger.exception(
                "Timeframe evaluation failed: %s | %s",
                symbol, timeframe
            )

            tf_diag.update({
                "status": "ERROR",
                "reason": str(exc)[:300]
            })

        if diagnostics is not None:
            diagnostics["timeframes"][timeframe] = tf_diag

    logger.info(
        "SCAN RESULT: %s | timeframes=%s | signals=%d",
        symbol,
        ",".join(timeframes),
        len(signals)
    )

    return signals
