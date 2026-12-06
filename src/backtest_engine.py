
import pandas as pd

from src.signal_engine import evaluate_signal


def run_backtest(
    symbol,
    timeframe,
    candles,
    warmup=230,
    fee_pct=0.05,
    slippage_pct=0.05
):
    if candles is None or len(candles) <= warmup + 5:
        return {
            "trades": [],
            "error": "Insufficient historical candles"
        }

    trades = []
    position = None

    for end in range(warmup, len(candles) - 1):
        history = candles.iloc[:end + 1]
        current = candles.iloc[end]
        next_bar = candles.iloc[end + 1]

        if position is not None:
            side = position["side"]
            stop = position["stop_loss"]
            target = position["target"]

            hit_stop = (
                current["Low"] <= stop if side == "BUY"
                else current["High"] >= stop
            )
            hit_target = (
                current["High"] >= target if side == "BUY"
                else current["Low"] <= target
            )

            if hit_stop or hit_target:
                # Conservative handling if both levels touched.
                exit_price = stop if hit_stop else target
                gross = (
                    (exit_price - position["entry"]) / position["entry"] * 100
                    if side == "BUY"
                    else (position["entry"] - exit_price) / position["entry"] * 100
                )

                net = gross - (2 * fee_pct) - (2 * slippage_pct)

                trades.append({
                    **position,
                    "exit_price": float(exit_price),
                    "gross_return_pct": round(gross, 4),
                    "net_return_pct": round(net, 4),
                    "exit_reason": "STOP_LOSS" if hit_stop else "TARGET"
                })

                position = None

        if position is not None:
            continue

        signal = evaluate_signal(
            symbol=symbol,
            timeframe=timeframe,
            df=history
        )

        if not signal:
            continue

        entry = float(next_bar["Open"])

        # Keep stop/target distances from the signal reference price.
        reference = float(signal["entry_reference"])
        stop_distance = abs(reference - signal["stop_loss_reference"])
        target_distance = abs(signal["target_reference"] - reference)

        if signal["side"] == "BUY":
            stop = entry - stop_distance
            target = entry + target_distance
        else:
            stop = entry + stop_distance
            target = entry - target_distance

        position = {
            "symbol": symbol,
            "timeframe": timeframe,
            "side": signal["side"],
            "signal_time": str(history.index[-1]),
            "entry_time": str(candles.index[end + 1]),
            "entry": float(entry),
            "stop_loss": float(stop),
            "target": float(target)
        }

    wins = [t for t in trades if t["net_return_pct"] > 0]
    losses = [t for t in trades if t["net_return_pct"] <= 0]

    gross_profit = sum(t["net_return_pct"] for t in wins)
    gross_loss = abs(sum(t["net_return_pct"] for t in losses))

    return {
        "symbol": symbol,
        "timeframe": timeframe,
        "total_trades": len(trades),
        "wins": len(wins),
        "losses": len(losses),
        "win_rate_pct": round(
            len(wins) / len(trades) * 100, 2
        ) if trades else 0,
        "net_return_pct": round(
            sum(t["net_return_pct"] for t in trades), 2
        ),
        "profit_factor": round(
            gross_profit / gross_loss, 2
        ) if gross_loss else None,
        "trades": trades,
        "open_position_at_end": position
    }
