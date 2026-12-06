
import logging
import pandas as pd

from src.indicators import add_advanced_indicators
from src.market_regime import classify_market
from src.risk_engine import build_paper_setup

logger = logging.getLogger(__name__)


def evaluate_signal(
    symbol,
    timeframe,
    df,
    min_score=8,
    max_risk_pct=1.0
):
    if df is None or len(df) < 220:
        return None

    try:
        data = add_advanced_indicators(df).dropna()

        if len(data) < 60:
            return None

        # Use a completed candle, not the currently forming candle.
        bar = data.iloc[-2]
        previous = data.iloc[-3]

        regime = classify_market(data.iloc[:-1])

        if regime["regime"] not in ("BULL_TREND", "BEAR_TREND"):
            return None

        price = float(bar["Close"])
        atr = float(bar["atr"])
        rsi = float(bar["rsi"])
        adx = float(bar["adx"])
        volume_ratio = float(bar["vol_ratio"])

        if min(price, atr) <= 0:
            return None

        bullish = (
            bar["ema_9"] > bar["ema_21"] > bar["ema_50"]
            and price > bar["ema_21"]
            and bar["macd"] > bar["macd_signal"]
            and bar["macd_hist"] > 0
            and price > bar["vwap"]
        )

        bearish = (
            bar["ema_9"] < bar["ema_21"] < bar["ema_50"]
            and price < bar["ema_21"]
            and bar["macd"] < bar["macd_signal"]
            and bar["macd_hist"] < 0
            and price < bar["vwap"]
        )

        if regime["regime"] == "BULL_TREND" and not bullish:
            return None

        if regime["regime"] == "BEAR_TREND" and not bearish:
            return None

        side = "BUY" if bullish else "SELL" if bearish else None
        if side is None:
            return None

        score = 0
        reasons = []

        if side == "BUY":
            if bar["ema_9"] > bar["ema_21"] > bar["ema_50"]:
                score += 2
                reasons.append("Bullish EMA alignment")
            if price > bar["vwap"]:
                score += 1
                reasons.append("Above VWAP")
            if bar["macd_hist"] > 0:
                score += 2
                reasons.append("Positive MACD histogram")
            if 45 <= rsi <= 68:
                score += 1
                reasons.append("RSI momentum zone")
            if volume_ratio >= 1.5:
                score += 1
                reasons.append("Above-average volume")
            if adx >= 25:
                score += 1
                reasons.append("Trend strength confirmed")
            if price > previous["swing_high"]:
                score += 1
                reasons.append("Breakout confirmation")

        else:
            if bar["ema_9"] < bar["ema_21"] < bar["ema_50"]:
                score += 2
                reasons.append("Bearish EMA alignment")
            if price < bar["vwap"]:
                score += 1
                reasons.append("Below VWAP")
            if bar["macd_hist"] < 0:
                score += 2
                reasons.append("Negative MACD histogram")
            if 32 <= rsi <= 55:
                score += 1
                reasons.append("RSI momentum zone")
            if volume_ratio >= 1.5:
                score += 1
                reasons.append("Above-average volume")
            if adx >= 25:
                score += 1
                reasons.append("Trend strength confirmed")
            if price < previous["swing_low"]:
                score += 1
                reasons.append("Breakdown confirmation")

        if adx < 20 or volume_ratio < 1.0:
            return None

        if score < min_score:
            return None

        setup = build_paper_setup(
            side=side,
            entry=price,
            atr=atr,
            max_risk_pct=max_risk_pct
        )

        if not setup["valid"]:
            logger.info("%s rejected: %s", symbol, setup["reason"])
            return None

        # Quality score is a filter score, NOT a win probability.
        quality = (
            "STRONG" if score >= 9
            else "MODERATE"
        )

        return {
            "symbol": symbol,
            "timeframe": timeframe,
            "side": side,
            "score": score,
            "max_score": 9,
            "quality": quality,
            "entry_reference": setup["entry"],
            "stop_loss_reference": setup["stop_loss"],
            "target_reference": setup["target"],
            "rr_ratio": setup["rr_ratio"],
            "risk_pct": setup["risk_pct"],
            "regime": regime["regime"],
            "reasons": reasons,
            "timestamp": str(data.index[-2]),
            "mode": "PAPER_RESEARCH_ONLY"
        }

    except Exception:
        logger.exception("Signal evaluation failed for %s", symbol)
        return None
