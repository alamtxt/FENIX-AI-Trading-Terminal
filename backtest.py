"""
Multi-timeframe backtest runner for 5m, 20m, and 1h setups.
Uses SmartAPI first for NSE symbols with yfinance fallback.
"""
import logging
from dataclasses import dataclass

import pandas as pd

from src.indicators import add_advanced_indicators
from src.strategy import TIMEFRAME_CONFIGS, _fetch_ohlcv, _get_daily_bias

logging.basicConfig(level=logging.INFO, format="%(message)s")
logger = logging.getLogger("backtest")

SYMBOLS = ["RELIANCE.NS", "TCS.NS", "INFY.NS", "BTC-USD", "ETH-USD"]


@dataclass
class TradeResult:
    symbol: str
    timeframe: str
    side: str
    entry: float
    sl: float
    tp: float
    exit_price: float
    outcome: str
    pnl_pct: float


def simulate_trade(
    df: pd.DataFrame,
    entry_idx: int,
    side: str,
    entry: float,
    sl: float,
    tp: float,
    max_bars: int = 36,
) -> TradeResult | None:
    for i in range(entry_idx + 1, min(entry_idx + max_bars + 1, len(df))):
        row = df.iloc[i]
        high = float(row["High"])
        low = float(row["Low"])

        if side == "BUY":
            if low <= sl:
                return TradeResult("", "", side, entry, sl, tp, sl, "SL", (sl - entry) / entry * 100)
            if high >= tp:
                return TradeResult("", "", side, entry, sl, tp, tp, "TARGET", (tp - entry) / entry * 100)
        else:
            if high >= sl:
                return TradeResult("", "", side, entry, sl, tp, sl, "SL", (entry - sl) / entry * 100)
            if low <= tp:
                return TradeResult("", "", side, entry, sl, tp, tp, "TARGET", (entry - tp) / entry * 100)

    last_close = float(df.iloc[min(entry_idx + max_bars, len(df) - 1)]["Close"])
    pnl = (last_close - entry) / entry * 100 if side == "BUY" else (entry - last_close) / entry * 100
    return TradeResult("", "", side, entry, sl, tp, last_close, "TIMEOUT", pnl)


def backtest_tf(symbol: str, timeframe: str) -> list[TradeResult]:
    cfg = TIMEFRAME_CONFIGS[timeframe]
    df_tf = _fetch_ohlcv(symbol, interval=timeframe, period=cfg["period"], lookback_days=cfg["lookback_days"])
    df_1d = _fetch_ohlcv(symbol, interval="1d", period="1y", lookback_days=365)
    if df_tf is None or df_tf.empty or df_1d is None or df_1d.empty:
        return []

    daily_bias = _get_daily_bias(df_1d)
    if not daily_bias:
        return []

    data_tf = add_advanced_indicators(df_tf).dropna()
    if len(data_tf) < 70:
        return []

    results: list[TradeResult] = []
    for i in range(55, len(data_tf) - 10, 4):
        bar = data_tf.iloc[i]
        price = float(bar["Close"])
        atr = float(bar["atr"])
        if atr <= 0 or float(bar["atr_pct"]) < cfg["min_atr_pct"] or float(bar["vol_ratio"]) < cfg["min_vol_ratio"]:
            continue

        if daily_bias == "BULL" and bar["ema_9"] > bar["ema_21"] > bar["ema_50"] and price > bar["vwap"] and bar["rsi"] >= 45:
            sl = price - cfg["sl_mult"] * atr
            tp = price + cfg["tp_mult"] * atr
            res = simulate_trade(data_tf, i, "BUY", price, sl, tp)
        elif daily_bias == "BEAR" and bar["ema_9"] < bar["ema_21"] < bar["ema_50"] and price < bar["vwap"] and bar["rsi"] <= 55:
            sl = price + cfg["sl_mult"] * atr
            tp = price - cfg["tp_mult"] * atr
            res = simulate_trade(data_tf, i, "SELL", price, sl, tp)
        else:
            continue

        if res:
            res.symbol = symbol
            res.timeframe = timeframe
            results.append(res)

    return results


if __name__ == "__main__":
    for tf in ["5m", "20m", "1h"]:
        tf_trades: list[TradeResult] = []
        for sym in SYMBOLS:
            tf_trades.extend(backtest_tf(sym, tf))
        wins = sum(1 for t in tf_trades if t.outcome == "TARGET")
        total = len(tf_trades)
        wr = (wins / total * 100) if total else 0.0
        logger.info("TF=%s | Trades=%d | Target Hits=%d | WinRate=%.1f%%", tf, total, wins, wr)
