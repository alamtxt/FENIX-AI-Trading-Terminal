
import logging

from src.data_validator import validate_ohlcv
from src.signal_engine import evaluate_signal

logger = logging.getLogger(__name__)


def scan_market(symbols, fetcher, timeframes=("5m", "20m", "1h")):
    results = []
    rejected = []

    for symbol in symbols:
        for timeframe in timeframes:
            try:
                df = fetcher(symbol, timeframe)

                valid, checked = validate_ohlcv(df, min_rows=220)
                if not valid:
                    rejected.append({
                        "symbol": symbol,
                        "timeframe": timeframe,
                        "reason": checked
                    })
                    continue

                signal = evaluate_signal(
                    symbol=symbol,
                    timeframe=timeframe,
                    df=checked
                )

                if signal:
                    results.append(signal)

            except Exception as exc:
                logger.exception(
                    "Scanner error: %s %s", symbol, timeframe
                )
                rejected.append({
                    "symbol": symbol,
                    "timeframe": timeframe,
                    "reason": str(exc)
                })

    results.sort(
        key=lambda x: (x["score"], x["rr_ratio"]),
        reverse=True
    )

    return {
        "signals": results,
        "rejected": rejected,
        "scanned_symbols": len(symbols),
        "signal_count": len(results),
        "rejected_count": len(rejected)
    }
